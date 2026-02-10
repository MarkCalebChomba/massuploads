#!/usr/bin/env python3
"""
Oda Pap Dashboard - Web Interface
==================================
Easy-to-use web interface for managing products, 
uploading to Firebase, and editing listings.

Run: python dashboard.py
Open: http://localhost:5000
"""

import os
import sys
import csv
import json
import re
from datetime import datetime
from pathlib import Path
from collections import defaultdict
from flask import Flask, render_template, request, jsonify, send_from_directory

# ═══════════════════════════════════════════════════════════════════════════════
# CONFIGURATION
# ═══════════════════════════════════════════════════════════════════════════════

BASE_DIR = Path(__file__).parent

# Organized folder structure
FOLDERS = {
    'csv': BASE_DIR / 'data' / 'csv',
    'images': BASE_DIR / 'data' / 'images' / 'selected',
    'compressed': BASE_DIR / 'data' / 'images' / 'compressed', 
    'database': BASE_DIR / 'data' / 'database',
    'config': BASE_DIR / 'config',
    'logs': BASE_DIR / 'logs',
    'templates': BASE_DIR / 'templates',
    'static': BASE_DIR / 'static',
    # Legacy paths (for backward compatibility)
    'legacy_images': BASE_DIR / 'compressed_selected_images',
}

# Create folders if they don't exist
for folder in FOLDERS.values():
    folder.mkdir(parents=True, exist_ok=True)

# File paths
CSV_PATH = FOLDERS['csv'] / 'full_merged_inventory_enhanced.csv'
DATABASE_PATH = FOLDERS['database'] / 'products_database.json'
UPLOAD_LOG_PATH = FOLDERS['database'] / 'upload_log.json'
FIREBASE_CREDENTIALS = FOLDERS['config'] / 'firebase_credentials.json'

# Use legacy image path if new one is empty
IMAGES_DIR = FOLDERS['legacy_images'] if FOLDERS['legacy_images'].exists() else FOLDERS['images']

# Firebase Configuration
FIREBASE_BUCKET = "oda-pap-d44c2.firebasestorage.app"
ADMIN_UID = "uNpOS5FPlRTrKi2xrG4Z5WIQOOn2"
MARKUP_RATE = 0.20  # 20% markup
DEFAULT_STOCK = 100

# Category Mapping
CATEGORY_MAPPING = {
    "Baby Care": ("Home & Garden", "Baby & Kids"),
    "Cleaning": ("Home & Garden", "Household Supplies"),
    "Cosmetics": ("Beauty & Health", "Skincare"),
    "Detergent": ("Home & Garden", "Household Supplies"),
    "Drinks": ("Food & Beverages", "Beverages"),
    "Candy": ("Food & Beverages", "Snacks & Sweets"),
    "Confectionery": ("Food & Beverages", "Snacks & Sweets"),
    "Snacks": ("Food & Beverages", "Snacks & Sweets"),
    "Glycerine": ("Beauty & Health", "Skincare"),
    "Hair Care": ("Beauty & Health", "Hair Care"),
    "Hair Food": ("Beauty & Health", "Hair Care"),
    "Hygiene": ("Beauty & Health", "Personal Care"),
    "Jelly": ("Beauty & Health", "Skincare"),
    "Laundry": ("Home & Garden", "Household Supplies"),
    "Misc": ("Home & Garden", "Other"),
    "Mtumba": ("Fashion", "Thrift & Vintage"),
    "Oral Care": ("Beauty & Health", "Personal Care"),
    "Sanitary": ("Beauty & Health", "Personal Care"),
    "Shoe Care": ("Fashion", "Shoe Accessories"),
    "Shower Gel": ("Beauty & Health", "Personal Care"),
    "Skincare": ("Beauty & Health", "Skincare"),
    "Soap": ("Beauty & Health", "Personal Care"),
}

# Flask App
app = Flask(__name__, 
    template_folder=str(FOLDERS['templates']),
    static_folder=str(FOLDERS['static'])
)
app.secret_key = 'odapap-secret-key-change-in-production'


# ═══════════════════════════════════════════════════════════════════════════════
# UTILITY FUNCTIONS
# ═══════════════════════════════════════════════════════════════════════════════

def parse_price(price_str):
    """Parse price from various formats."""
    if not price_str or str(price_str).strip() == "":
        return None
    match = re.search(r'[\d,]+\.?\d*', str(price_str).replace(",", ""))
    return float(match.group()) if match else None


def parse_retail_per_piece(price_str):
    """Parse retail per-piece price from formats like '60pp', '60 per piece', etc."""
    if not price_str or str(price_str).strip() == "":
        return None
    price_str = str(price_str).lower()
    # Match patterns like "60pp", "60 pp", "60/pp", "60 per piece"
    match = re.search(r'([\d,]+\.?\d*)\s*(?:pp|per\s*piece|/\s*piece)', price_str)
    if match:
        return float(match.group(1).replace(",", ""))
    return None


def parse_pack_quantity(size_quantity):
    """Parse pack quantity from size string."""
    if not size_quantity:
        return 1, "unit"
    
    size_str = str(size_quantity).lower()
    
    # Handle ranges (e.g., "30-35 pcs")
    bale_match = re.search(r'(\d+)\s*-\s*(\d+)\s*(?:pcs|pieces|pairs?)', size_str)
    if bale_match:
        low, high = int(bale_match.group(1)), int(bale_match.group(2))
        return (low + high) // 2, "pieces"
    
    # Handle multiplication (e.g., "44pcs x 6")
    mult_match = re.search(r'(\d+)\s*pcs?\s*x\s*(\d+)', size_str)
    if mult_match:
        return int(mult_match.group(1)) * int(mult_match.group(2)), "pieces"
    
    # Handle simple count (e.g., "12pcs")
    pcs_match = re.search(r'(\d+)\s*(?:pcs?|pieces?|packs?|bottles?)', size_str)
    if pcs_match:
        return int(pcs_match.group(1)), "pieces"
    
    # Handle multiplied packs (e.g., "4 x 6")
    pack_mult = re.search(r'(\d+)\s*x\s*(\d+)', size_str)
    if pack_mult:
        return int(pack_mult.group(1)) * int(pack_mult.group(2)), "pieces"
    
    return 1, "unit"


def calculate_prices(wholesale_price, retail_pack_price, retail_per_piece, pack_quantity):
    """
    Calculate prices:
    - Wholesale: original cost + markup
    - Retail: from CSV, or auto-calculate with 30% markup if missing
    """
    if wholesale_price is None:
        return None
    
    # Wholesale prices (our cost + our markup)
    wholesale_cost = round(wholesale_price)  # Original cost
    wholesale_marked_up = round(wholesale_price * (1 + MARKUP_RATE))  # With our markup
    wholesale_per_unit = round(wholesale_marked_up / pack_quantity) if pack_quantity > 1 else wholesale_marked_up
    
    # Retail prices - if missing from CSV, calculate with 30% markup over wholesale
    if retail_pack_price:
        retail_pack = round(retail_pack_price)
    else:
        retail_pack = round(wholesale_marked_up * 1.30)  # 30% above our wholesale price
    
    if retail_per_piece:
        retail_piece = round(retail_per_piece)
    else:
        retail_piece = round(retail_pack / pack_quantity) if pack_quantity > 0 else retail_pack
    
    return {
        'wholesale_cost': wholesale_cost,           # Our cost per pack
        'wholesale_pack': wholesale_marked_up,      # Our selling price per pack (with markup)
        'wholesale_unit': wholesale_per_unit,       # Our selling price per unit (with markup)
        'retail_pack': retail_pack,                 # Market retail price per pack
        'retail_piece': retail_piece,               # Market retail price per piece
        'pack_quantity': pack_quantity,
    }


def load_database():
    """Load products database."""
    if DATABASE_PATH.exists():
        with open(DATABASE_PATH, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {}


def save_database(data):
    """Save products database with backup."""
    if DATABASE_PATH.exists():
        backup = DATABASE_PATH.with_suffix('.backup.json')
        # Remove old backup if exists
        if backup.exists():
            backup.unlink()
        DATABASE_PATH.rename(backup)
    
    with open(DATABASE_PATH, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def load_csv():
    """Load CSV inventory."""
    products = []
    if CSV_PATH.exists():
        with open(CSV_PATH, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                retail_str = row.get('Price_Retail', '')
                products.append({
                    'category': row.get('Category', '').strip(),
                    'product_name': row.get('Product_Name', '').strip(),
                    'variant_detail': row.get('Variant_Detail', '').strip(),
                    'size_quantity': row.get('Size_Quantity', '').strip(),
                    'price_wholesale': parse_price(row.get('Price_Wholesale', '')),
                    'price_retail_pack': parse_price(retail_str),  # Retail per pack
                    'price_retail_piece': parse_retail_per_piece(retail_str),  # Retail per piece (from "60pp" format)
                    'additional_notes': row.get('Additional_Notes', '').strip(),
                    'enhanced_name': row.get('Enhanced_Name', '').strip(),
                    'description': row.get('Description', '').strip(),
                })
    return products


def scan_images():
    """Scan all images in categories."""
    images_by_category = {}
    if IMAGES_DIR.exists():
        for cat_dir in IMAGES_DIR.iterdir():
            if cat_dir.is_dir():
                images = list(cat_dir.glob('*.jpg')) + list(cat_dir.glob('*.png'))
                images_by_category[cat_dir.name] = len(images)
    return images_by_category


def get_stats():
    """Get dashboard statistics."""
    csv_data = load_csv()
    db = load_database()
    images = scan_images()
    
    categories = defaultdict(int)
    for p in csv_data:
        categories[p['category']] += 1
    
    return {
        'csv_products': len(csv_data),
        'categories': len(categories),
        'database_products': len(db),
        'total_images': sum(images.values()),
        'images_by_category': images,
        'products_by_category': dict(categories),
        'firebase_ready': FIREBASE_CREDENTIALS.exists(),
    }


# ═══════════════════════════════════════════════════════════════════════════════
# PRODUCT BUILDING
# ═══════════════════════════════════════════════════════════════════════════════

def find_product_images(category, product_name, variant, size):
    """Find images matching a product."""
    images = []
    cat_dir = IMAGES_DIR / category
    
    if not cat_dir.exists():
        return images
    
    # Build search pattern
    search_parts = [product_name]
    if variant:
        search_parts.append(variant)
    if size:
        search_parts.append(size)
    
    search_key = "_".join(search_parts)
    
    def normalize(s):
        return re.sub(r'[^\w]', '_', str(s)).replace('__', '_').strip('_').lower()
    
    norm_key = normalize(search_key)
    
    for img in cat_dir.iterdir():
        if img.suffix.lower() in ['.jpg', '.jpeg', '.png', '.webp']:
            if normalize(img.stem).startswith(norm_key):
                # Store relative path: Category/filename.jpg
                relative_path = f"{category}/{img.name}"
                images.append(relative_path)
    
    # Sort: MAIN first, then VAR, then SUP
    def sort_key(path):
        name = Path(path).stem
        if '_MAIN' in name: return (0, name)
        if '_VAR_' in name: return (1, name)
        if '_SUP_' in name: return (2, name)
        return (3, name)
    
    return sorted(images, key=sort_key)[:5]


def build_product_listing(category, product_name, variants):
    """Build a single product listing."""
    # Get Firebase category
    if category in CATEGORY_MAPPING:
        main_cat, sub_cat = CATEGORY_MAPPING[category]
    else:
        main_cat, sub_cat = "Home & Garden", "Other"
    
    first_variant = variants[0]
    all_images = []
    variations = []
    lowest_price = float('inf')
    
    # Determine common pack info for naming
    pack_sizes = set()
    for var in variants:
        size = var['size_quantity']
        if size:
            pack_sizes.add(size)
    
    # Create descriptive name with pack info
    if len(pack_sizes) == 1:
        # Single pack size - include in name
        display_name = f"{product_name} ({list(pack_sizes)[0]})"
    elif len(pack_sizes) > 1:
        # Multiple pack sizes - create descriptive name
        # Extract pack quantities to show range
        pack_nums = []
        for size in pack_sizes:
            # Try to extract number from size (e.g., "12pcs" -> 12)
            match = re.search(r'(\d+)\s*(?:pcs|pc|pack|bars?|bottles?|pieces?)', size, re.IGNORECASE)
            if match:
                pack_nums.append(int(match.group(1)))
        
        if pack_nums:
            pack_nums.sort()
            display_name = f"{product_name} ({pack_nums[0]}-{pack_nums[-1]} Pack Options)"
        else:
            display_name = f"{product_name} (Multiple Pack Sizes)"
    else:
        display_name = product_name
    
    for var in variants:
        pack_qty, unit_label = parse_pack_quantity(var['size_quantity'])
        prices = calculate_prices(
            var['price_wholesale'],
            var.get('price_retail_pack'),
            var.get('price_retail_piece'),
            pack_qty
        )
        
        if prices is None:
            continue
        
        attr_name = var['variant_detail'] or var['size_quantity'] or "Standard"
        if var['size_quantity'] and var['variant_detail']:
            attr_name = f"{var['variant_detail']} - {var['size_quantity']}"
        
        # Find images
        var_images = find_product_images(
            var['category'],
            var['product_name'],
            var['variant_detail'],
            var['size_quantity']
        )
        for img in var_images[:2]:
            if img not in all_images:
                all_images.append(img)
        
        variation_attr = {
            'attr_name': attr_name,
            'stock': DEFAULT_STOCK,
            'packQuantity': pack_qty,
            'unitLabel': unit_label,
            # Wholesale prices (our cost + markup)
            'wholesaleCost': prices['wholesale_cost'],      # Our cost
            'wholesalePack': prices['wholesale_pack'],      # Our selling price (with markup)
            'wholesaleUnit': prices['wholesale_unit'],      # Per unit with markup
            # Retail prices (from CSV - actual market price, NO markup)
            'retailPack': prices['retail_pack'],            # Market retail per pack
            'retailPiece': prices['retail_piece'],          # Market retail per piece
            # Legacy fields for compatibility
            'price': prices['wholesale_pack'],
            'originalPrice': prices['wholesale_cost'],
            'retailPrice': prices['retail_piece'],  # For listing.js compatibility
        }
        
        if prices['wholesale_pack'] < lowest_price:
            lowest_price = prices['wholesale_pack']
        
        var_type = "Size" if re.search(r'\d+\s*(g|kg|ml|l|pcs|pack)', attr_name.lower()) else "Variant"
        var_group = next((v for v in variations if v['title'] == var_type), None)
        if not var_group:
            var_group = {'title': var_type, 'attributes': []}
            variations.append(var_group)
        var_group['attributes'].append(variation_attr)
    
    if not variations:
        return None
    
    return {
        'name': display_name,  # Descriptive name with pack info
        'brand': product_name,
        'description': first_variant['description'],
        'category': main_cat,
        'subcategory': sub_cat,
        'subsubcategory': category,
        'variations': variations,
        'totalStock': DEFAULT_STOCK * sum(len(v['attributes']) for v in variations),
        'price': lowest_price if lowest_price != float('inf') else 0,
        'originalPrice': lowest_price if lowest_price != float('inf') else 0,  # For listing.js compatibility
        'imagePaths': all_images[:5],
        'imageUrls': [],
        'createdAt': datetime.now().isoformat(),
        'updatedAt': datetime.now().isoformat(),
        'status': 'pending',
    }


def build_all_products():
    """Build all products from CSV."""
    csv_data = load_csv()
    
    # Group by product name
    groups = defaultdict(list)
    for p in csv_data:
        key = f"{p['category']}_{p['product_name']}"
        groups[key].append(p)
    
    # Build listings
    products = {}
    for key, variants in groups.items():
        category = variants[0]['category']
        product_name = variants[0]['product_name']
        listing = build_product_listing(category, product_name, variants)
        if listing:
            products[key] = listing
    
    save_database(products)
    return len(products)


# ═══════════════════════════════════════════════════════════════════════════════
# FIREBASE UPLOAD
# ═══════════════════════════════════════════════════════════════════════════════

firebase_initialized = False
db_client = None
storage_bucket = None

def init_firebase():
    """Initialize Firebase."""
    global firebase_initialized, db_client, storage_bucket
    
    if firebase_initialized:
        return True
    
    if not FIREBASE_CREDENTIALS.exists():
        return False
    
    try:
        import firebase_admin
        from firebase_admin import credentials, firestore, storage
        
        # Always reinitialize to ensure correct bucket
        if firebase_admin._apps:
            firebase_admin.delete_app(firebase_admin.get_app())
        
        cred = credentials.Certificate(str(FIREBASE_CREDENTIALS))
        firebase_admin.initialize_app(cred, {'storageBucket': FIREBASE_BUCKET})
        
        db_client = firestore.client()
        storage_bucket = storage.bucket()
        firebase_initialized = True
        print(f"✅ Firebase initialized with bucket: {FIREBASE_BUCKET}")
        return True
    except Exception as e:
        print(f"Firebase error: {e}")
        return False


def upload_product_to_firebase(product_key, product_data):
    """Upload a single product to Firebase. Updates existing if found by productKey."""
    if not init_firebase():
        return None, "Firebase not configured"
    
    from firebase_admin import storage
    
    try:
        # Check if product already exists by productKey (prevent duplicates)
        existing_doc = None
        existing_image_urls = []
        query = db_client.collection('Listings').where('productKey', '==', product_key).limit(1).get()
        
        for doc in query:
            existing_doc = doc
            existing_image_urls = doc.to_dict().get('imageUrls', [])
            break
        
        # Upload images only if there are new ones to upload
        image_urls = existing_image_urls  # Keep existing URLs by default
        image_paths = product_data.get('imagePaths', [])
        
        if image_paths:
            # Only upload new images if we have local paths
            image_urls = []
            timestamp = int(datetime.now().timestamp())
            
            for i, img_path in enumerate(image_paths):
                # Handle relative paths (e.g., "Category/image.jpg")
                full_path = IMAGES_DIR / img_path
                if not full_path.exists():
                    # Try absolute path
                    full_path = Path(img_path)
                
                if full_path.exists():
                    blob_path = f"listings/{ADMIN_UID}/{product_key}_{i}.jpg"
                    blob = storage_bucket.blob(blob_path)
                    blob.upload_from_filename(str(full_path), content_type='image/jpeg')
                    
                    # Use Firebase Storage public URL format (works with uniform bucket access)
                    # Format: https://firebasestorage.googleapis.com/v0/b/{bucket}/o/{path}?alt=media
                    encoded_path = blob_path.replace('/', '%2F')
                    public_url = f"https://firebasestorage.googleapis.com/v0/b/{FIREBASE_BUCKET}/o/{encoded_path}?alt=media"
                    image_urls.append(public_url)
        
        # Prepare document
        doc_data = {k: v for k, v in product_data.items() if k != 'imagePaths'}
        doc_data['productKey'] = product_key  # Store key for duplicate detection
        doc_data['imageUrls'] = image_urls
        doc_data['uploaderId'] = ADMIN_UID
        doc_data['status'] = 'active'
        doc_data['updatedAt'] = datetime.now().isoformat()
        
        # Update existing or create new
        if existing_doc:
            # Update existing document
            existing_doc.reference.update(doc_data)
            return existing_doc.id, None
        else:
            # Create new document
            doc_data['createdAt'] = datetime.now().isoformat()
            doc_ref = db_client.collection('Listings').document()
            doc_ref.set(doc_data)
            return doc_ref.id, None
            
    except Exception as e:
        return None, str(e)


# ═══════════════════════════════════════════════════════════════════════════════
# WEB ROUTES
# ═══════════════════════════════════════════════════════════════════════════════

@app.route('/')
def dashboard():
    """Main dashboard."""
    return render_template('dashboard.html', stats=get_stats())


@app.route('/products')
def products_page():
    """Products list page."""
    db = load_database()
    return render_template('products.html', products=db)


@app.route('/upload')
def upload_page():
    """Upload to Firebase page."""
    stats = get_stats()
    return render_template('upload.html', stats=stats)


@app.route('/settings')
def settings_page():
    """Settings page."""
    return render_template('settings.html', 
        firebase_ready=FIREBASE_CREDENTIALS.exists(),
        markup_rate=MARKUP_RATE,
        admin_uid=ADMIN_UID
    )


# ═══════════════════════════════════════════════════════════════════════════════
# API ENDPOINTS
# ═══════════════════════════════════════════════════════════════════════════════

@app.route('/api/stats')
def api_stats():
    """Get statistics."""
    return jsonify(get_stats())


@app.route('/api/products')
def api_products():
    """Get all products."""
    db = load_database()
    products = []
    for key, data in db.items():
        products.append({
            'key': key,
            **data,
            'image': data.get('imagePaths', [''])[0] if data.get('imagePaths') else None
        })
    return jsonify(products)


@app.route('/api/products/<path:key>')
def api_product(key):
    """Get single product."""
    db = load_database()
    if key in db:
        return jsonify({'key': key, **db[key]})
    return jsonify({'error': 'Not found'}), 404


@app.route('/api/products/<path:key>', methods=['PUT'])
def api_update_product(key):
    """Update a product."""
    db = load_database()
    if key not in db:
        return jsonify({'error': 'Not found'}), 404
    
    data = request.json
    product = db[key]
    
    # Update allowed fields
    if 'name' in data:
        product['name'] = data['name']
    if 'brand' in data:
        product['brand'] = data['brand']
    if 'description' in data:
        product['description'] = data['description']
    if 'price' in data:
        product['price'] = int(data['price'])
    if 'totalStock' in data:
        product['totalStock'] = int(data['totalStock'])
    if 'variations' in data:
        product['variations'] = data['variations']
    
    product['updatedAt'] = datetime.now().isoformat()
    save_database(db)
    
    return jsonify({'success': True, 'product': product})


@app.route('/api/products/<path:key>', methods=['DELETE'])
def api_delete_product(key):
    """Delete a product."""
    db = load_database()
    if key in db:
        del db[key]
        save_database(db)
        return jsonify({'success': True})
    return jsonify({'error': 'Not found'}), 404


@app.route('/api/build', methods=['POST'])
def api_build():
    """Build products from CSV."""
    try:
        count = build_all_products()
        return jsonify({'success': True, 'count': count})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/upload', methods=['POST'])
def api_upload():
    """Upload products to Firebase."""
    if not init_firebase():
        return jsonify({'error': 'Firebase not configured'}), 400
    
    db = load_database()
    data = request.json
    keys = data.get('keys', list(db.keys()))
    
    results = []
    for key in keys:
        if key in db:
            doc_id, error = upload_product_to_firebase(key, db[key])
            results.append({
                'key': key,
                'name': db[key].get('name'),
                'success': doc_id is not None,
                'doc_id': doc_id,
                'error': error
            })
            if doc_id:
                db[key]['status'] = 'uploaded'
                db[key]['firebase_id'] = doc_id
    
    save_database(db)
    
    # Save upload log
    with open(UPLOAD_LOG_PATH, 'w', encoding='utf-8') as f:
        json.dump(results, f, indent=2)
    
    return jsonify({
        'success': True,
        'uploaded': sum(1 for r in results if r['success']),
        'failed': sum(1 for r in results if not r['success']),
        'results': results
    })


@app.route('/api/upload/<path:key>', methods=['POST'])
def api_upload_single(key):
    """Upload single product to Firebase."""
    if not init_firebase():
        return jsonify({'error': 'Firebase not configured'}), 400
    
    db = load_database()
    if key not in db:
        return jsonify({'error': 'Product not found'}), 404
    
    doc_id, error = upload_product_to_firebase(key, db[key])
    
    if doc_id:
        db[key]['status'] = 'uploaded'
        db[key]['firebase_id'] = doc_id
        save_database(db)
        return jsonify({'success': True, 'doc_id': doc_id})
    
    return jsonify({'error': error}), 500


@app.route('/api/check-firebase')
def api_check_firebase():
    """Check Firebase connection."""
    if init_firebase():
        return jsonify({'connected': True, 'project': 'oda-pap-d44c2'})
    return jsonify({'connected': False, 'error': 'Credentials not found or invalid'})


@app.route('/api/reset-status', methods=['POST'])
def api_reset_status():
    """Reset upload status for all products."""
    try:
        db = load_database()
        count = 0
        for key in db:
            if db[key].get('status') == 'uploaded':
                db[key]['status'] = 'pending'
                if 'firebase_id' in db[key]:
                    del db[key]['firebase_id']
                count += 1
        save_database(db)
        return jsonify({'success': True, 'count': count})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/clear-database', methods=['POST'])
def api_clear_database():
    """Clear all products from database."""
    try:
        save_database({})
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/products/<path:key>/quick-update', methods=['PUT'])
def api_quick_update_product(key):
    """Quick update product from table view - name, pack size, pieces, prices, stock."""
    try:
        db = load_database()
        if key not in db:
            return jsonify({'error': 'Product not found'}), 404
        
        data = request.json
        product = db[key]
        
        # Update name
        if 'name' in data:
            product['name'] = data['name']
        
        # Update stock
        if 'stock' in data:
            product['totalStock'] = int(data['stock'])
        
        # Update variations prices and pack info
        if product.get('variations'):
            for var in product['variations']:
                if var.get('attributes'):
                    for attr in var['attributes']:
                        # Update pack size (attribute name/description)
                        if 'packSize' in data:
                            attr['attr_name'] = data['packSize']
                        
                        # Update number of pieces in pack
                        if 'packQuantity' in data:
                            attr['packQuantity'] = int(data['packQuantity'])
                            # Also recalculate wholesale per unit
                            if 'wholesalePack' in data and int(data['packQuantity']) > 0:
                                attr['wholesaleUnit'] = round(float(data['wholesalePack']) / int(data['packQuantity']), 2)
                        
                        # Update prices
                        if 'wholesaleCost' in data:
                            attr['wholesaleCost'] = float(data['wholesaleCost'])
                            attr['originalPrice'] = float(data['wholesaleCost'])
                        if 'wholesalePack' in data:
                            attr['wholesalePack'] = float(data['wholesalePack'])
                            attr['price'] = float(data['wholesalePack'])
                        if 'retailPack' in data:
                            attr['retailPack'] = float(data['retailPack'])
                        if 'retailPiece' in data:
                            attr['retailPiece'] = float(data['retailPiece'])
                            attr['retailPrice'] = float(data['retailPiece'])
        
        save_database(db)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/bulk-price-update', methods=['POST'])
def api_bulk_price_update():
    """Bulk update prices for multiple products."""
    try:
        data = request.json
        apply_to = data.get('applyTo', 'all')
        category = data.get('category', '')
        selected_keys = data.get('selectedKeys', [])
        price_field = data.get('priceField', 'wholesalePack')
        adjust_type = data.get('adjustType', 'percent_increase')
        value = float(data.get('value', 0))
        
        db = load_database()
        updated = 0
        
        for key, product in db.items():
            # Check if product should be updated
            if apply_to == 'category':
                prod_cat = product.get('subsubcategory') or product.get('category', '')
                if prod_cat != category:
                    continue
            elif apply_to == 'selected':
                if key not in selected_keys:
                    continue
            
            # Update prices in all variations
            if product.get('variations'):
                for var in product['variations']:
                    fields_to_update = []
                    if price_field == 'all':
                        fields_to_update = ['wholesaleCost', 'wholesalePack', 'retailPack', 'retailPiece']
                    else:
                        fields_to_update = [price_field]
                    
                    for field in fields_to_update:
                        old_price = float(var.get(field, 0))
                        new_price = old_price
                        
                        if adjust_type == 'percent_increase':
                            new_price = old_price * (1 + value / 100)
                        elif adjust_type == 'percent_decrease':
                            new_price = old_price * (1 - value / 100)
                        elif adjust_type == 'set_markup':
                            # Set markup from cost
                            cost = float(var.get('wholesaleCost', 0))
                            if cost > 0:
                                new_price = cost * (1 + value / 100)
                        elif adjust_type == 'fixed_add':
                            new_price = old_price + value
                        elif adjust_type == 'fixed_subtract':
                            new_price = max(0, old_price - value)
                        
                        var[field] = round(new_price, 2)
                
                updated += 1
        
        save_database(db)
        return jsonify({'success': True, 'count': updated})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/images/<path:filepath>')
def serve_image(filepath):
    """Serve product images."""
    # Try the direct path first
    full_path = IMAGES_DIR / filepath
    if full_path.exists():
        return send_from_directory(IMAGES_DIR, filepath)
    
    # Try extracting from legacy full path format
    if 'compressed_selected_images/' in filepath:
        relative = filepath.split('compressed_selected_images/')[-1]
        full_path = IMAGES_DIR / relative
        if full_path.exists():
            return send_from_directory(IMAGES_DIR, relative)
    
    # Try just the filename in any category
    filename = Path(filepath).name
    for cat_dir in IMAGES_DIR.iterdir():
        if cat_dir.is_dir():
            potential = cat_dir / filename
            if potential.exists():
                return send_from_directory(cat_dir, filename)
    
    # Return placeholder image
    return '', 404


@app.route('/api/quick-price-update', methods=['POST'])
def api_quick_price_update():
    """Quick update prices for a product variant."""
    try:
        data = request.json
        key = data.get('key')
        var_index = data.get('varIndex', 0)
        attr_index = data.get('attrIndex', 0)
        field = data.get('field')
        value = data.get('value')
        
        db = load_database()
        if key not in db:
            return jsonify({'error': 'Product not found'}), 404
        
        product = db[key]
        if product['variations'] and len(product['variations']) > var_index:
            attrs = product['variations'][var_index]['attributes']
            if len(attrs) > attr_index:
                if value == '' or value is None:
                    attrs[attr_index][field] = None
                else:
                    attrs[attr_index][field] = int(value)
                product['updatedAt'] = datetime.now().isoformat()
                save_database(db)
                return jsonify({'success': True})
        
        return jsonify({'error': 'Invalid index'}), 400
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/rescan-images/<path:key>', methods=['POST'])
def api_rescan_images(key):
    """Rescan images for a product from the selected images folder."""
    try:
        db = load_database()
        if key not in db:
            return jsonify({'error': 'Product not found'}), 404
        
        product = db[key]
        category = product.get('subsubcategory') or key.split('_')[0]
        brand = product.get('brand', '')
        
        # Find all images for this product
        all_images = []
        cat_dir = IMAGES_DIR / category
        
        if cat_dir.exists():
            # Get all variants to search for
            search_terms = [brand.lower().replace(' ', '_')]
            for var in product.get('variations', []):
                for attr in var.get('attributes', []):
                    name = attr.get('attr_name', '')
                    if name:
                        search_terms.append(name.lower().replace(' ', '_').replace('-', '_'))
            
            for img in cat_dir.iterdir():
                if img.suffix.lower() in ['.jpg', '.jpeg', '.png', '.webp']:
                    img_lower = img.stem.lower()
                    for term in search_terms:
                        if term in img_lower:
                            rel_path = f"{category}/{img.name}"
                            if rel_path not in all_images:
                                all_images.append(rel_path)
                            break
        
        # Sort: MAIN first
        def sort_key(path):
            name = Path(path).stem
            if '_MAIN' in name: return (0, name)
            if '_VAR_' in name: return (1, name)
            if '_SUP_' in name: return (2, name)
            return (3, name)
        
        product['imagePaths'] = sorted(all_images, key=sort_key)[:10]
        product['updatedAt'] = datetime.now().isoformat()
        save_database(db)
        
        return jsonify({
            'success': True, 
            'images': product['imagePaths'],
            'count': len(product['imagePaths'])
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/test-firebase', methods=['POST'])
def api_test_firebase():
    """Test Firebase connection."""
    global FIREBASE_BUCKET, firebase_initialized, storage_bucket, db_client
    
    try:
        data = request.json or {}
        bucket_name = data.get('bucket', FIREBASE_BUCKET)
        
        # Reset Firebase to test with new bucket
        import firebase_admin
        from firebase_admin import credentials, firestore, storage
        
        # Delete existing app if any
        if firebase_admin._apps:
            firebase_admin.delete_app(firebase_admin.get_app())
            firebase_initialized = False
        
        if not FIREBASE_CREDENTIALS.exists():
            return jsonify({'success': False, 'error': 'Credentials file not found'})
        
        cred = credentials.Certificate(str(FIREBASE_CREDENTIALS))
        firebase_admin.initialize_app(cred, {'storageBucket': bucket_name})
        
        db_client = firestore.client()
        storage_bucket = storage.bucket()
        
        # Test listing buckets
        bucket_exists = storage_bucket.exists()
        
        if bucket_exists:
            FIREBASE_BUCKET = bucket_name
            firebase_initialized = True
            return jsonify({
                'success': True, 
                'message': f'Connected to Firebase! Bucket: {bucket_name}',
                'bucket': bucket_name
            })
        else:
            return jsonify({
                'success': False, 
                'error': f'Bucket "{bucket_name}" does not exist. Please create it in Firebase Console → Storage'
            })
            
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/upload-all', methods=['POST'])
def api_upload_all():
    """Upload all pending products to Firebase."""
    try:
        db = load_database()
        pending = [k for k, v in db.items() if v.get('status') != 'uploaded']
        
        if not pending:
            return jsonify({'success': True, 'message': 'No pending products', 'uploaded': 0, 'failed': 0})
        
        uploaded = 0
        failed = 0
        errors = []
        
        for key in pending:
            product = db[key]
            doc_id, error = upload_product_to_firebase(key, product)
            if doc_id:
                product['status'] = 'uploaded'
                product['firebaseId'] = doc_id
                product['uploadedAt'] = datetime.now().isoformat()
                uploaded += 1
            else:
                failed += 1
                errors.append(f"{key}: {error}")
        
        save_database(db)
        
        return jsonify({
            'success': True,
            'uploaded': uploaded,
            'failed': failed,
            'errors': errors[:5]  # Only show first 5 errors
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════════════════

if __name__ == '__main__':
    print("\n" + "="*60)
    print("🏪 ODA PAP DASHBOARD")
    print("="*60)
    print(f"\n📂 Folders:")
    print(f"   CSV:      {FOLDERS['csv']}")
    print(f"   Images:   {IMAGES_DIR}")
    print(f"   Database: {FOLDERS['database']}")
    print(f"   Config:   {FOLDERS['config']}")
    print(f"\n🔥 Firebase: {'✅ Configured' if FIREBASE_CREDENTIALS.exists() else '❌ Not configured'}")
    print(f"\n🌐 Starting server at http://localhost:8500")
    print("="*60 + "\n")
    
    # Use waitress for stable serving on Windows
    try:
        from waitress import serve
        print("Using Waitress server...")
        serve(app, host='0.0.0.0', port=8500)
    except ImportError:
        print("Waitress not installed, using Flask dev server...")
        app.run(debug=False, host='0.0.0.0', port=8500, threaded=True)
