"""
Image Selector V2 - Modern Product Image Management
A comprehensive Flask web app for managing product images with variations support
"""
from flask import Flask, render_template, request, jsonify, send_from_directory, abort
import csv
import os
import json
import shutil
import time
import threading
import subprocess
import re
import base64
from pathlib import Path
from collections import defaultdict
from urllib.parse import quote, unquote

try:
    from bing_image_downloader import downloader
    DOWNLOADER_AVAILABLE = True
except ImportError:
    DOWNLOADER_AVAILABLE = False

app = Flask(__name__)

# Configuration - use data folder structure
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / 'data'
CSV_DIR = DATA_DIR / 'csv'

# Find the CSV file
CSV_FILE = str(CSV_DIR / 'full_merged_inventory_enhanced.csv')
if not Path(CSV_FILE).exists():
    # Try alternative names
    for name in ['full_merged_inventory.csv', 'all_inventory.csv']:
        alt_path = CSV_DIR / name
        if alt_path.exists():
            CSV_FILE = str(alt_path)
            break

IMAGES_DIR = 'compressed_downloaded_images'
LOCAL_IMAGES_DIR = 'compressed_local_images'
SELECTED_FILE = str(DATA_DIR / 'selected_items.json')
SELECTED_IMAGES_DIR = 'compressed_selected_images'
COMPRESSED_DIR = 'compressed_images'
PROGRESS_FILE = str(DATA_DIR / 'download_progress.json')
COMPRESS_SCRIPT = 'compress-folder.js'

# Ensure directories exist
os.makedirs(IMAGES_DIR, exist_ok=True)
os.makedirs(SELECTED_IMAGES_DIR, exist_ok=True)
os.makedirs(COMPRESSED_DIR, exist_ok=True)

# Global state
download_lock = threading.Lock()
compress_lock = threading.Lock()

# Image role types
IMAGE_ROLES = {
    'main': 'Main Product Image',
    'variation': 'Variation Image',
    'supporting': 'Supporting Image'
}


def safe_filename(name):
    """Convert a string to a safe filename"""
    return re.sub(r'[<>:"/\\|?*]', '_', name)


def build_item_key(category, description, variant, size):
    """Create a unique key for an item"""
    variant_part = variant or 'no-variant'
    size_part = size or 'no-size'
    return f"{category}_{description}_{variant_part}_{size_part}"


def build_product_key(category, description):
    """Create a key for a product (ignoring variants)"""
    return f"{category}_{description}"


def load_progress():
    """Load download progress"""
    if os.path.exists(PROGRESS_FILE):
        try:
            with open(PROGRESS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {'active': False, 'completed': 0, 'total': 0, 'current_item': '', 'completed_categories': []}


def save_progress(progress):
    """Save download progress"""
    try:
        with open(PROGRESS_FILE, 'w', encoding='utf-8') as f:
            json.dump(progress, f, indent=2, ensure_ascii=False)
    except Exception:
        pass


def load_inventory():
    """Load inventory from CSV organized by category"""
    inventory = defaultdict(list)
    
    with open(CSV_FILE, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            category = row['Category']
            product = row.get('Product_Name', '')
            variant = row.get('Variant_Detail', '')
            inventory[category].append({
                'category': category,
                'description': product,
                'variant': variant,
                'size': row.get('Size_Quantity', ''),
                'price_wholesale': row.get('Price_Wholesale', ''),
                'price_retail': row.get('Price_Retail', ''),
                'notes': row.get('Additional_Notes', '')
            })
    
    return dict(inventory)


def get_products_grouped():
    """Get inventory grouped by product (combining variants)"""
    inventory = load_inventory()
    products = defaultdict(lambda: {'variants': [], 'category': ''})
    
    for category, items in inventory.items():
        for item in items:
            product_key = build_product_key(category, item['description'])
            products[product_key]['category'] = category
            products[product_key]['description'] = item['description']
            products[product_key]['variants'].append(item)
    
    return dict(products)


def get_item_prefix(item):
    """Generate filename prefix for an item"""
    variant = item.get('variant', '')
    size = item.get('size', '')
    desc = safe_filename(item['description'])[:30]
    variant_part = f"_{safe_filename(variant)}" if variant else ''
    size_part = f"_{safe_filename(size)}" if size else ''
    return f"{desc}{variant_part}{size_part}"


def scan_directory_images(directory, recursive=True):
    """Scan a directory for images"""
    images = []
    if not os.path.exists(directory):
        return images
    
    image_extensions = ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.heic', '.heif', '.bmp', '.tiff')
    
    try:
        if recursive:
            for root, dirs, files in os.walk(directory):
                for filename in files:
                    if filename.lower().endswith(image_extensions):
                        full_path = os.path.join(root, filename)
                        rel_path = os.path.relpath(full_path, directory)
                        images.append({
                            'filename': filename,
                            'rel_path': rel_path,
                            'full_path': full_path,
                            'folder': os.path.dirname(rel_path) or 'root'
                        })
        else:
            for filename in os.listdir(directory):
                if filename.lower().endswith(image_extensions):
                    full_path = os.path.join(directory, filename)
                    images.append({
                        'filename': filename,
                        'rel_path': filename,
                        'full_path': full_path,
                        'folder': 'root'
                    })
    except Exception as e:
        print(f"Error scanning directory {directory}: {e}")
    
    return images


def get_images_for_item(item):
    """Get downloaded images for an item"""
    category_folder = os.path.join(IMAGES_DIR, safe_filename(item['category']))
    
    if not os.path.exists(category_folder):
        return []
    
    item_prefix = get_item_prefix(item)
    images = []
    
    try:
        for filename in os.listdir(category_folder):
            if filename.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp')):
                # Include images that match this item's prefix or all images if no prefix match
                if filename.startswith(item_prefix) or not item_prefix:
                    images.append({
                        'filename': filename,
                        'path': f'/images/{quote(safe_filename(item["category"]))}/{quote(filename)}',
                        'source': 'downloaded'
                    })
    except Exception as e:
        print(f"Error reading images: {e}")
    
    return images


def get_all_images_for_category(category):
    """Get ALL images in a category folder"""
    category_folder = os.path.join(IMAGES_DIR, safe_filename(category))
    
    if not os.path.exists(category_folder):
        return []
    
    images = []
    try:
        for filename in os.listdir(category_folder):
            if filename.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp')):
                images.append({
                    'filename': filename,
                    'path': f'/images/{quote(safe_filename(category))}/{quote(filename)}',
                    'source': 'downloaded'
                })
    except Exception as e:
        print(f"Error reading category images: {e}")
    
    return images


def get_local_images(search_term=''):
    """Get images from local storage with optional search"""
    images = []
    
    if not os.path.exists(LOCAL_IMAGES_DIR):
        return images
    
    all_images = scan_directory_images(LOCAL_IMAGES_DIR, recursive=True)
    
    for img in all_images:
        # Apply search filter if provided
        if search_term:
            search_lower = search_term.lower()
            if (search_lower not in img['filename'].lower() and 
                search_lower not in img['folder'].lower()):
                continue
        
        images.append({
            'filename': img['filename'],
            'path': f'/local_images/{quote(img["rel_path"])}',
            'folder': img['folder'],
            'source': 'local'
        })
    
    return images


def load_selected_items():
    """Load previously selected items"""
    if os.path.exists(SELECTED_FILE):
        try:
            with open(SELECTED_FILE, 'r', encoding='utf-8') as f:
                content = f.read().strip()
                if content:
                    return json.loads(content)
        except (json.JSONDecodeError, Exception):
            pass
    return {}


def save_selected_items(selected):
    """Save selected items"""
    try:
        with open(SELECTED_FILE, 'w', encoding='utf-8') as f:
            json.dump(selected, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"Error saving selected items: {e}")
        raise


def get_completion_stats():
    """Get statistics about form completion"""
    inventory = load_inventory()
    selected = load_selected_items()
    
    total_items = 0
    completed_items = 0
    items_with_main = 0
    items_with_variations = 0
    
    incomplete = []
    
    for category, items in inventory.items():
        for item in items:
            total_items += 1
            item_key = build_item_key(
                item['category'],
                item['description'],
                item.get('variant', ''),
                item['size']
            )
            
            if item_key in selected:
                sel_data = selected[item_key]
                has_main = bool(sel_data.get('main_image'))
                has_any = bool(sel_data.get('images') or sel_data.get('main_image'))
                
                if has_any:
                    completed_items += 1
                if has_main:
                    items_with_main += 1
                if sel_data.get('variation_images'):
                    items_with_variations += 1
                    
                if not has_main:
                    incomplete.append({
                        'item': item,
                        'reason': 'Missing main image',
                        'key': item_key
                    })
            else:
                incomplete.append({
                    'item': item,
                    'reason': 'Not started',
                    'key': item_key
                })
    
    return {
        'total': total_items,
        'completed': completed_items,
        'with_main': items_with_main,
        'with_variations': items_with_variations,
        'incomplete': incomplete[:50],  # Limit to 50 for display
        'incomplete_count': len(incomplete),
        'completion_percent': round((completed_items / total_items * 100) if total_items > 0 else 0, 1)
    }


def copy_image_to_selected(src_path, item, role='supporting', index=0):
    """Copy and compress an image to the selected images folder with proper naming"""
    from PIL import Image
    
    category_dir = os.path.join(SELECTED_IMAGES_DIR, safe_filename(item['category']))
    os.makedirs(category_dir, exist_ok=True)
    
    item_prefix = get_item_prefix(item)
    
    if role == 'main':
        new_name = f"{item_prefix}_MAIN.jpg"
    elif role == 'variation':
        new_name = f"{item_prefix}_VAR_{index:02d}.jpg"
    else:
        new_name = f"{item_prefix}_SUP_{index:02d}.jpg"
    
    dest_path = os.path.join(category_dir, new_name)
    
    # Resolve source path
    if src_path.startswith('/local_images/'):
        # Compressed local images are all .jpg
        rel_path = unquote(src_path.replace('/local_images/', ''))
        rel_path_jpg = os.path.splitext(rel_path)[0] + '.jpg'
        actual_src = os.path.join(LOCAL_IMAGES_DIR, rel_path_jpg)
    elif src_path.startswith('/images/'):
        # Compressed downloaded images are all .jpg
        rel_path = unquote(src_path.replace('/images/', ''))
        rel_path_jpg = os.path.splitext(rel_path)[0] + '.jpg'
        actual_src = os.path.join(IMAGES_DIR, rel_path_jpg)
    elif src_path.startswith('/cropped_images/'):
        # Cropped images
        rel_path = unquote(src_path.replace('/cropped_images/', ''))
        actual_src = os.path.join('cropped_images', rel_path)
    else:
        actual_src = src_path
    
    if os.path.exists(actual_src):
        try:
            # Open and compress the image
            img = Image.open(actual_src)
            
            # Convert RGBA to RGB if necessary
            if img.mode in ('RGBA', 'LA', 'P'):
                background = Image.new('RGB', img.size, (255, 255, 255))
                if img.mode == 'P':
                    img = img.convert('RGBA')
                background.paste(img, mask=img.split()[-1] if img.mode in ('RGBA', 'LA') else None)
                img = background
            
            # Resize if too large
            max_size = (1200, 1200)
            img.thumbnail(max_size, Image.Resampling.LANCZOS)
            
            # Save with compression
            img.save(dest_path, 'JPEG', quality=85, optimize=True)
            
            print(f"Compressed and saved: {dest_path}")
            return dest_path
        except Exception as e:
            print(f"Error compressing/copying image: {e}")
    else:
        print(f"Source image not found: {actual_src}")
    
    return None


# ============ ROUTES ============

@app.route('/')
def index():
    """Main dashboard"""
    inventory = load_inventory()
    categories = sorted(inventory.keys())
    selected = load_selected_items()
    stats = get_completion_stats()
    
    category_stats = {}
    for cat in categories:
        items = inventory[cat]
        cat_completed = 0
        for item in items:
            key = build_item_key(item['category'], item['description'], item.get('variant', ''), item['size'])
            if key in selected and (selected[key].get('main_image') or selected[key].get('images')):
                cat_completed += 1
        category_stats[cat] = {
            'total': len(items),
            'completed': cat_completed
        }
    
    return render_template('index_v2.html',
                         categories=categories,
                         stats=stats,
                         category_stats=category_stats,
                         inventory=inventory,
                         local_available=os.path.exists(LOCAL_IMAGES_DIR))


@app.route('/upload_csv', methods=['GET', 'POST'])
def upload_csv():
    """Upload and process a new CSV inventory file"""
    if request.method == 'POST':
        if 'csv_file' not in request.files:
            return jsonify({'success': False, 'message': 'No file uploaded'}), 400
        
        file = request.files['csv_file']
        if file.filename == '':
            return jsonify({'success': False, 'message': 'No file selected'}), 400
        
        if not file.filename.endswith('.csv'):
            return jsonify({'success': False, 'message': 'File must be a CSV'}), 400
        
        try:
            # Save uploaded file
            csv_path = 'uploaded_inventory.csv'
            file.save(csv_path)
            
            # Validate and load CSV
            with open(csv_path, 'r', encoding='utf-8-sig') as f:
                reader = csv.DictReader(f)
                rows = list(reader)
                
                if not rows:
                    return jsonify({'success': False, 'message': 'CSV file is empty'}), 400
                
                # Check required columns
                required_cols = ['category', 'description', 'size']
                first_row = rows[0]
                missing = [col for col in required_cols if col not in first_row]
                
                if missing:
                    return jsonify({
                        'success': False,
                        'message': f'CSV missing required columns: {", ".join(missing)}. Required: category, description, size'
                    }), 400
            
            # Update the CSV file path
            global CSV_FILE
            CSV_FILE = csv_path
            
            return jsonify({
                'success': True,
                'message': f'CSV uploaded successfully! {len(rows)} items loaded.',
                'items': len(rows)
            })
            
        except Exception as e:
            return jsonify({'success': False, 'message': f'Error processing CSV: {str(e)}'}), 500
    
    # GET request - show upload form
    return render_template('upload_csv.html')


@app.route('/category/<category_name>')
def category_view(category_name):
    """View items in a category with completion tracking"""
    inventory = load_inventory()
    items = inventory.get(category_name, [])
    selected = load_selected_items()
    
    # Enrich items with status
    for item in items:
        item['images'] = get_images_for_item(item)
        item_key = build_item_key(
            item['category'],
            item['description'],
            item.get('variant', ''),
            item['size']
        )
        item['item_key'] = item_key
        sel_data = selected.get(item_key, {})
        item['selected'] = bool(sel_data)
        item['main_image'] = sel_data.get('main_image')
        item['variation_images'] = sel_data.get('variation_images', [])
        item['supporting_images'] = sel_data.get('supporting_images', [])
        item['is_complete'] = bool(sel_data.get('main_image'))
    
    completed = len([i for i in items if i['is_complete']])
    
    return render_template('category_v2.html',
                         category=category_name,
                         items=items,
                         selected_count=completed,
                         total_count=len(items))


@app.route('/compact/<category_name>')
def compact_category_view(category_name):
    """Compact image selector for a category - designed for speed"""
    inventory = load_inventory()
    items = inventory.get(category_name, [])
    selected = load_selected_items()
    
    # Prepare items with selection status
    items_with_status = []
    for item in items:
        item_key = build_item_key(
            item['category'],
            item['description'],
            item.get('variant', ''),
            item['size']
        )
        item_data = {
            'category': item['category'],
            'description': item['description'],
            'variant': item.get('variant', ''),
            'size': item['size'],
            'price_wholesale': item.get('price_wholesale', ''),
            'price_retail': item.get('price_retail', ''),
            'selected': item_key in selected,
            'selected_images': selected.get(item_key, {}).get('images', [])
        }
        items_with_status.append(item_data)
    
    return render_template('image_selector_compact.html',
                         category=category_name,
                         items=items_with_status,
                         selected=selected,
                         items_json=json.dumps(items_with_status, ensure_ascii=False))


@app.route('/product/<category>/<product_name>')
def product_view(category, product_name):
    """Single product focus view - the main editing interface"""
    inventory = load_inventory()
    items = inventory.get(category, [])
    selected = load_selected_items()
    
    # Find all variants of this product
    product_items = [i for i in items if i['description'] == product_name]
    
    if not product_items:
        abort(404)
    
    # Get all downloaded images for category
    category_images = get_all_images_for_category(category)
    
    # Get ALL local images (don't filter by product name - let user browse all)
    local_images = get_local_images('')
    
    # Enrich each variant
    for item in product_items:
        item_key = build_item_key(item['category'], item['description'], item.get('variant', ''), item['size'])
        item['item_key'] = item_key
        item['images'] = get_images_for_item(item)
        
        sel_data = selected.get(item_key, {})
        
        # Load structured data
        main_img = sel_data.get('main_image')
        var_imgs = sel_data.get('variation_images', [])
        sup_imgs = sel_data.get('supporting_images', [])
        
        # Handle legacy data (migration on the fly)
        if not main_img and not var_imgs and not sup_imgs and sel_data.get('images'):
            legacy_images = sel_data.get('images', [])
            if legacy_images:
                main_img = legacy_images[0]
                # If there are more images, treat them as supporting by default
                if len(legacy_images) > 1:
                    sup_imgs = legacy_images[1:]
        
        item['main_image'] = main_img
        item['variation_images'] = var_imgs
        item['supporting_images'] = sup_imgs
        item['is_complete'] = bool(main_img)
    
    # Find next/prev products
    all_products = sorted(set(i['description'] for i in items))
    current_idx = all_products.index(product_name) if product_name in all_products else 0
    prev_product = all_products[current_idx - 1] if current_idx > 0 else None
    next_product = all_products[current_idx + 1] if current_idx < len(all_products) - 1 else None
    
    # Sort category images: 
    # 1. Images matching product name (starts with)
    # 2. Images matching similar names
    # 3. All other images
    
    # Simple sorting based on string similarity to product name
    clean_name = safe_filename(product_name).replace('_', ' ').lower()
    
    def sort_score(img):
        filename = img['filename'].lower()
        if filename.startswith(safe_filename(product_name).lower()):
            return 0  # Priority 1: Exact prefix match
        elif clean_name in filename.replace('_', ' '):
            return 1  # Priority 2: Contains name
        else:
            return 2  # All others
            
    category_images.sort(key=sort_score)
    
    return render_template('product_v2_compact.html',
                         category=category,
                         product_name=product_name,
                         variants=product_items,
                         category_images=category_images,
                         local_images=local_images,
                         prev_product=prev_product,
                         next_product=next_product,
                         product_index=current_idx + 1,
                         total_products=len(all_products))


@app.route('/incomplete')
def incomplete_view():
    """View all incomplete items"""
    stats = get_completion_stats()
    return render_template('incomplete_v2.html', stats=stats)


@app.route('/local_browser')
def local_browser():
    """Browse local images folder"""
    folder = request.args.get('folder', '')
    search = request.args.get('search', '')
    
    base_path = LOCAL_IMAGES_DIR
    if folder:
        base_path = os.path.join(LOCAL_IMAGES_DIR, folder)
    
    if not os.path.exists(base_path):
        return render_template('local_browser_v2.html',
                             folders=[],
                             images=[],
                             current_folder=folder,
                             search=search,
                             error="Directory not found")
    
    # Get subfolders
    folders = []
    try:
        for item in os.listdir(base_path):
            item_path = os.path.join(base_path, item)
            if os.path.isdir(item_path):
                folders.append({
                    'name': item,
                    'path': os.path.join(folder, item) if folder else item
                })
    except Exception:
        pass
    
    # Get images in current folder
    images = []
    if search:
        images = get_local_images(search)
    else:
        for img in scan_directory_images(base_path, recursive=False):
            rel_from_root = os.path.join(folder, img['filename']) if folder else img['filename']
            images.append({
                'filename': img['filename'],
                'path': f'/local_images/{quote(rel_from_root)}',
                'folder': folder or 'root',
                'source': 'local'
            })
    
    return render_template('local_browser_v2.html',
                         folders=sorted(folders, key=lambda x: x['name']),
                         images=images,
                         current_folder=folder,
                         search=search)


# ============ API ROUTES ============

@app.route('/api/save_selection', methods=['POST'])
def api_save_selection():
    """Save image selection for an item with roles"""
    try:
        data = request.json
        if not data:
            return jsonify({'success': False, 'error': 'No data provided'}), 400
        
        category = data.get('category')
        description = data.get('description')
        variant = data.get('variant', '')
        size = data.get('size')
        
        if not category or not description or not size:
            return jsonify({'success': False, 'error': 'Missing required fields'}), 400
        
        main_image = data.get('main_image')
        variation_images = data.get('variation_images', [])
        supporting_images = data.get('supporting_images', [])
        
        item_key = build_item_key(category, description, variant, size)
        item = {'category': category, 'description': description, 'variant': variant, 'size': size}
        
        selected = load_selected_items()
        
        # Copy images to selected folder
        copied_main = None
        copied_variations = []
        copied_supporting = []
        
        if main_image:
            copied_main = copy_image_to_selected(main_image, item, 'main')
        
        for idx, img in enumerate(variation_images):
            copied = copy_image_to_selected(img, item, 'variation', idx)
            if copied:
                copied_variations.append(img)
        
        for idx, img in enumerate(supporting_images):
            copied = copy_image_to_selected(img, item, 'supporting', idx)
            if copied:
                copied_supporting.append(img)
        
        # Update selection data
        selected[item_key] = {
            'category': category,
            'description': description,
            'variant': variant,
            'size': size,
            'main_image': main_image,
            'variation_images': variation_images,
            'supporting_images': supporting_images,
            'images': [main_image] + variation_images + supporting_images if main_image else variation_images + supporting_images,
            'image_count': len([main_image] if main_image else []) + len(variation_images) + len(supporting_images),
            'updated_at': time.strftime('%Y-%m-%d %H:%M:%S')
        }
        
        save_selected_items(selected)
        
        return jsonify({
            'success': True,
            'message': f'Saved selection for {description}',
            'data': selected[item_key]
        })
    except Exception as e:
        print(f"Error in api_save_selection: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/remove_selection', methods=['POST'])
def api_remove_selection():
    """Remove selection for an item"""
    data = request.json
    item_key = build_item_key(
        data['category'],
        data['description'],
        data.get('variant', ''),
        data['size']
    )
    
    selected = load_selected_items()
    if item_key in selected:
        del selected[item_key]
        save_selected_items(selected)
    
    return jsonify({'success': True})


@app.route('/api/download_images', methods=['POST'])
def api_download_images():
    """Download images for an item"""
    if not DOWNLOADER_AVAILABLE:
        return jsonify({'success': False, 'message': 'Downloader not available'}), 500
    
    data = request.json
    category = data['category']
    description = data['description']
    variant = data.get('variant', '')
    size = data['size']
    limit = data.get('limit', 20)
    custom_keyword = data.get('custom_keyword', '')
    
    item = {'category': category, 'description': description, 'variant': variant, 'size': size}
    
    if custom_keyword:
        search_query = custom_keyword
    else:
        search_query = f"{description} {variant}".strip()
    
    try:
        temp_dir = 'temp_downloads'
        
        try:
            downloader.download(
                search_query,
                limit=limit,
                output_dir=temp_dir,
                adult_filter_off=True,
                force_replace=False,
                timeout=60
            )
        except Exception as download_error:
            print(f"Download error: {download_error}")
            # Continue anyway to process any partial downloads
        
        # Move to category folder
        category_folder = os.path.join(IMAGES_DIR, safe_filename(category))
        os.makedirs(category_folder, exist_ok=True)
        
        item_prefix = get_item_prefix(item)
        temp_search_folder = os.path.join(temp_dir, search_query)
        
        moved_count = 0
        error_count = 0
        existing_count = len([f for f in os.listdir(category_folder) if f.startswith(item_prefix)]) if os.path.exists(category_folder) else 0
        
        if os.path.exists(temp_search_folder):
            for idx, filename in enumerate(os.listdir(temp_search_folder)):
                if filename.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp')):
                    new_name = f"{item_prefix}_{existing_count + idx + 1:03d}.jpg"
                    src = os.path.join(temp_search_folder, filename)
                    dst = os.path.join(category_folder, new_name)
                    try:
                        # Compress and convert to JPEG during download
                        img = Image.open(src)
                        
                        # Convert RGBA to RGB for JPEG
                        if img.mode in ('RGBA', 'LA', 'P'):
                            background = Image.new('RGB', img.size, (255, 255, 255))
                            if img.mode == 'P':
                                img = img.convert('RGBA')
                            background.paste(img, mask=img.split()[-1] if img.mode in ('RGBA', 'LA') else None)
                            img = background
                        elif img.mode != 'RGB':
                            img = img.convert('RGB')
                        
                        # Resize if too large
                        max_size = (1200, 1200)
                        img.thumbnail(max_size, Image.Resampling.LANCZOS)
                        
                        # Save compressed JPEG
                        img.save(dst, 'JPEG', quality=85, optimize=True)
                        moved_count += 1
                    except Exception as e:
                        print(f"Error compressing {filename}: {e}")
                        # Fallback to simple move if compression fails
                        try:
                            shutil.move(src, dst)
                            moved_count += 1
                        except:
                            error_count += 1
            
            # Cleanup temp folder
            try:
                shutil.rmtree(temp_search_folder)
            except Exception as cleanup_error:
                print(f"Cleanup error: {cleanup_error}")
        
        images = get_images_for_item(item)
        
        success_msg = f'Downloaded and compressed {moved_count} images'
        if error_count > 0:
            success_msg += f' ({error_count} failed)'
        
        return jsonify({
            'success': True,
            'message': success_msg,
            'images': images
        })
    except Exception as e:
        print(f"Download API error: {str(e)}")
        return jsonify({'success': False, 'message': f'Download failed: {str(e)}'}), 500


@app.route('/api/search_local', methods=['GET'])
def api_search_local():
    """Search local images"""
    search = request.args.get('q', '')
    limit = int(request.args.get('limit', 50))
    
    images = get_local_images(search)[:limit]
    
    return jsonify({
        'success': True,
        'images': images,
        'count': len(images)
    })


@app.route('/api/compress_images', methods=['POST'])
def api_compress_images():
    """Compress selected images using Node.js script"""
    data = request.json
    source_dir = data.get('source_dir', SELECTED_IMAGES_DIR)
    dest_dir = data.get('dest_dir', COMPRESSED_DIR)
    
    if not os.path.exists(COMPRESS_SCRIPT):
        return jsonify({'success': False, 'message': 'Compress script not found'}), 404
    
    try:
        result = subprocess.run(
            ['node', COMPRESS_SCRIPT, source_dir, dest_dir],
            capture_output=True,
            text=True,
            timeout=600
        )
        
        return jsonify({
            'success': result.returncode == 0,
            'message': result.stdout or result.stderr,
            'output': result.stdout,
            'errors': result.stderr
        })
    except subprocess.TimeoutExpired:
        return jsonify({'success': False, 'message': 'Compression timed out'}), 500
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@app.route('/api/completion_stats', methods=['GET'])
def api_completion_stats():
    """Get completion statistics"""
    return jsonify(get_completion_stats())


@app.route('/api/save_cropped_image', methods=['POST'])
def api_save_cropped_image():
    """Save a cropped image"""
    try:
        if 'image' not in request.files:
            return jsonify({'success': False, 'message': 'No image provided'}), 400
        
        image_file = request.files['image']
        original_path = request.form.get('original_path', '')
        
        print(f"Cropping image from path: {original_path}")
        
        # Strip base URL if present (handle full URLs)
        if original_path.startswith('http://') or original_path.startswith('https://'):
            # Extract just the path part
            from urllib.parse import urlparse
            parsed = urlparse(original_path)
            original_path = parsed.path
            print(f"Extracted path from URL: {original_path}")
        
        # Parse original path to determine source directory
        if original_path.startswith('/local_images/'):
            source_dir = LOCAL_IMAGES_DIR
            rel_path = unquote(original_path.replace('/local_images/', ''))
        elif original_path.startswith('/images/'):
            source_dir = IMAGES_DIR
            rel_path = unquote(original_path.replace('/images/', ''))
        elif original_path.startswith('/selected_images/'):
            source_dir = SELECTED_IMAGES_DIR
            rel_path = unquote(original_path.replace('/selected_images/', ''))
        elif original_path.startswith('/cropped_images/'):
            # Already a cropped image - use it as is
            source_dir = 'cropped_images'
            rel_path = unquote(original_path.replace('/cropped_images/', ''))
        else:
            print(f"Invalid path format: {original_path}")
            return jsonify({'success': False, 'message': f'Invalid image path format: {original_path}'}), 400
        
        # Create cropped directory structure
        cropped_base = 'cropped_images'
        os.makedirs(cropped_base, exist_ok=True)
        
        # Maintain directory structure for cropped images
        dir_part = os.path.dirname(rel_path)
        cropped_dir = os.path.join(cropped_base, dir_part) if dir_part else cropped_base
        os.makedirs(cropped_dir, exist_ok=True)
        
        # Generate filename for cropped image
        filename = os.path.basename(rel_path)
        name_without_ext = os.path.splitext(filename)[0]
        # Remove previous _cropped_timestamp suffixes
        name_without_ext = name_without_ext.split('_cropped_')[0]
        timestamp = int(time.time())
        cropped_filename = f"{name_without_ext}_cropped_{timestamp}.jpg"
        cropped_path = os.path.join(cropped_dir, cropped_filename)
        
        # Save the cropped image
        image_file.save(cropped_path)
        
        print(f"Cropped image saved to: {cropped_path}")
        
        # Return the path that can be used in the frontend
        web_path = f"/cropped_images/{quote(os.path.join(dir_part, cropped_filename) if dir_part else cropped_filename)}"
        
        return jsonify({
            'success': True,
            'message': 'Cropped image saved successfully',
            'cropped_path': web_path,
            'original_path': original_path
        })
        
    except Exception as e:
        print(f"Error saving cropped image: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': str(e)}), 500


@app.route('/api/get_selection/<item_key>')
def api_get_selection(item_key):
    """Get selection for a specific item"""
    selected = load_selected_items()
    return jsonify(selected.get(item_key, {}))


@app.route('/download_progress')
def download_progress():
    """Get download progress"""
    return jsonify(load_progress())


# ============ IMAGE SERVING ============

@app.route('/images/<path:filename>')
def serve_image(filename):
    """Serve downloaded images"""
    decoded = unquote(filename)
    # Compressed images are all .jpg
    decoded = os.path.splitext(decoded)[0] + '.jpg'
    return send_from_directory(IMAGES_DIR, decoded)


@app.route('/local_images/<path:filename>')
def serve_local_image(filename):
    """Serve local images"""
    decoded = unquote(filename)
    # Compressed images are all .jpg
    decoded = os.path.splitext(decoded)[0] + '.jpg'
    return send_from_directory(LOCAL_IMAGES_DIR, decoded)


@app.route('/selected_images/<path:filename>')
def serve_selected_image(filename):
    """Serve selected images"""
    decoded = unquote(filename)
    # Compressed images are all .jpg
    decoded = os.path.splitext(decoded)[0] + '.jpg'
    return send_from_directory(SELECTED_IMAGES_DIR, decoded)


@app.route('/cropped_images/<path:filename>')
def serve_cropped_image(filename):
    """Serve cropped images"""
    decoded = unquote(filename)
    return send_from_directory('cropped_images', decoded)


# ============ LEGACY ROUTES (for compatibility) ============

@app.route('/select_images', methods=['POST'])
def select_images():
    """Legacy endpoint - redirects to new API"""
    data = request.json
    data['supporting_images'] = data.get('selected_images', [])
    return api_save_selection()


@app.route('/selected_items')
def selected_items():
    """View all selected items"""
    selected = load_selected_items()
    by_category = defaultdict(list)
    for item_key, item_data in selected.items():
        by_category[item_data['category']].append(item_data)
    
    return render_template('selected_v2.html',
                         selected=dict(by_category),
                         total=len(selected))


@app.route('/export_selected')
def export_selected():
    """Export selected items as JSON"""
    return jsonify(load_selected_items())


@app.route('/api/save_edited_image', methods=['POST'])
def save_edited_image():
    """Save an edited image (overwrite original)"""
    data = request.json
    original_path = data.get('original_path')
    image_data = data.get('image_data')  # base64 string
    
    if not original_path or not image_data:
        return jsonify({'success': False, 'message': 'Missing data'})

    try:
        # Resolve real path
        if original_path.startswith('/local_images/'):
            rel_path = unquote(original_path.replace('/local_images/', ''))
            real_path = os.path.join(LOCAL_IMAGES_DIR, rel_path)
        elif original_path.startswith('/images/'):
            rel_path = unquote(original_path.replace('/images/', ''))
            real_path = os.path.join(IMAGES_DIR, rel_path)
        else:
            return jsonify({'success': False, 'message': 'Invalid path'})
            
        # Decode base64
        if ',' in image_data:
            header, encoded = image_data.split(",", 1)
        else:
            encoded = image_data
            
        img_bytes = base64.b64decode(encoded)
        
        # Backup original just in case?
        # backup_path = real_path + ".bak"
        # if not os.path.exists(backup_path):
        #     shutil.copy2(real_path, backup_path)
        
        # Save (overwrite)
        with open(real_path, "wb") as f:
            f.write(img_bytes)
            
        return jsonify({'success': True})
    except Exception as e:
        print(f"Error saving edited image: {e}")
        return jsonify({'success': False, 'message': str(e)})


@app.route('/api/images_for_item/<category>/<description>/<variant>/<size>')
def api_images_for_item_path(category, description, variant, size):
    """Get images for a specific item - path-based API endpoint"""
    item = {
        'category': category,
        'description': description,
        'variant': variant,
        'size': size
    }
    
    images = get_images_for_item(item)
    return jsonify({'images': images})


@app.route('/api/images_for_item')
def api_images_for_item():
    """Get images for a specific item - query param API endpoint"""
    category = request.args.get('category', '')
    description = request.args.get('description', '')
    variant = request.args.get('variant', '')
    size = request.args.get('size', '')
    
    item = {
        'category': category,
        'description': description,
        'variant': variant,
        'size': size
    }
    
    images = get_images_for_item(item)
    return jsonify({'images': images})


@app.route('/api/local_folders')
def api_local_folders():
    """Get list of folders in local images directory"""
    folders = []
    if os.path.exists(LOCAL_IMAGES_DIR):
        for name in sorted(os.listdir(LOCAL_IMAGES_DIR)):
            folder_path = os.path.join(LOCAL_IMAGES_DIR, name)
            if os.path.isdir(folder_path):
                folders.append(name)
    return jsonify({'folders': folders})


@app.route('/api/local_images/<folder>')
def api_local_images_path(folder):
    """Get images from a specific local folder - path-based API"""
    limit = 500
    images = []
    
    folder_path = os.path.join(LOCAL_IMAGES_DIR, folder)
    if os.path.exists(folder_path) and os.path.isdir(folder_path):
        try:
            for filename in os.listdir(folder_path)[:limit]:
                if filename.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp')):
                    images.append(f'/local_images/{folder}/{filename}')
        except Exception as e:
            print(f"Error reading folder {folder}: {e}")
    
    return jsonify({'images': images})


@app.route('/api/local_images')
def api_local_images():
    """Get images from local storage, optionally filtered by folder"""
    folder = request.args.get('folder', '')
    limit = int(request.args.get('limit', 500))
    
    images = []
    
    if folder:
        # Specific folder
        folder_path = os.path.join(LOCAL_IMAGES_DIR, folder)
        if os.path.exists(folder_path) and os.path.isdir(folder_path):
            try:
                for filename in os.listdir(folder_path)[:limit]:
                    if filename.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp')):
                        images.append(f'/local_images/{folder}/{filename}')
            except Exception as e:
                print(f"Error reading folder {folder}: {e}")
    else:
        # All folders
        if os.path.exists(LOCAL_IMAGES_DIR):
            remaining = limit
            for subfolder in sorted(os.listdir(LOCAL_IMAGES_DIR)):
                if remaining <= 0:
                    break
                folder_path = os.path.join(LOCAL_IMAGES_DIR, subfolder)
                if os.path.isdir(folder_path):
                    try:
                        for filename in os.listdir(folder_path)[:remaining]:
                            if filename.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp')):
                                images.append(f'/local_images/{subfolder}/{filename}')
                                remaining -= 1
                                if remaining <= 0:
                                    break
                    except Exception as e:
                        print(f"Error reading folder {subfolder}: {e}")
    
    return jsonify({'images': images})


@app.route('/api/all_local_images')
def api_all_local_images():
    """Get ALL local images with pagination support"""
    page = int(request.args.get('page', 1))
    per_page = int(request.args.get('per_page', 200))
    folder = request.args.get('folder', '')
    search = request.args.get('search', '').lower()
    
    all_images = []
    
    if folder:
        folder_path = os.path.join(LOCAL_IMAGES_DIR, folder)
        if os.path.exists(folder_path):
            for filename in os.listdir(folder_path):
                if filename.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp')):
                    if not search or search in filename.lower():
                        all_images.append(f'/local_images/{folder}/{filename}')
    else:
        if os.path.exists(LOCAL_IMAGES_DIR):
            for subfolder in sorted(os.listdir(LOCAL_IMAGES_DIR)):
                folder_path = os.path.join(LOCAL_IMAGES_DIR, subfolder)
                if os.path.isdir(folder_path):
                    for filename in os.listdir(folder_path):
                        if filename.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp')):
                            if not search or search in filename.lower():
                                all_images.append(f'/local_images/{subfolder}/{filename}')
    
    # Pagination
    total = len(all_images)
    start = (page - 1) * per_page
    end = start + per_page
    paginated = all_images[start:end]
    
    return jsonify({
        'images': paginated,
        'total': total,
        'page': page,
        'per_page': per_page,
        'total_pages': (total + per_page - 1) // per_page
    })


@app.route('/search')
def search():
    """Search items"""
    query = request.args.get('q', '').lower()
    inventory = load_inventory()
    
    results = []
    for category, items in inventory.items():
        for item in items:
            if (query in item['description'].lower() or 
                query in category.lower() or 
                query in item.get('variant', '').lower()):
                results.append(item)
    
    return render_template('search_v2.html', query=query, results=results)


if __name__ == '__main__':
    print("\n" + "="*60)
    print("🖼️  IMAGE SELECTOR V2 - Product Image Management")
    print("="*60)
    print(f"\n📂 Downloaded Images: {os.path.abspath(IMAGES_DIR)}")
    print(f"📂 Local Images: {LOCAL_IMAGES_DIR}")
    print(f"📂 Selected Images: {os.path.abspath(SELECTED_IMAGES_DIR)}")
    print(f"\n🌐 Access the app at: http://127.0.0.1:8501")
    print("="*60 + "\n")
    app.run(debug=True, port=8501)
