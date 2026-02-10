# 🏪 Oda Pap Product Manager

A simple tool to manage and upload products to Firebase.

---

## 🚀 How to Start

**Double-click `START.bat`** - That's it!

This opens:
- Dashboard: http://localhost:5000
- Image Selector: http://localhost:5001

---

## 📋 Quick Guide

### 1️⃣ First Time Setup
1. Open **Settings** (gear icon)
2. Click **Test Connection**
3. If it fails: Enable Storage in Firebase Console

### 2️⃣ Edit Products
- Go to **Products**
- Click **Edit** to change details
- Click on prices to edit them directly
- Click 📷 to manage images

### 3️⃣ Upload to Firebase
- Go to **Upload**
- Click **Upload All Pending**
- Done!

---

## 🔧 Common Tasks

| Task | How to do it |
|------|--------------|
| Edit a product | Products → Edit button |
| Change price | Products → Click on price → Type new value |
| Add images | Products → 📷 button → Opens Image Selector |
| Refresh images | Products → 🔄 button |
| Upload one product | Products → Upload button (green) |
| Upload all products | Upload → Upload All Pending |

---

## ⚠️ Problems?

### "Bucket does not exist"
1. Go to [Firebase Console](https://console.firebase.google.com)
2. Click **Storage** → **Get Started**
3. Come back and click **Test Connection**

### Products not loading
- Check `data/csv/` has your CSV files
- Dashboard → Build Database

### Images not showing
- Check `compressed_selected_images/` folder
- Click 🔄 Rescan on product

---

## 📁 Important Files

```
START.bat                      ← Start here!
config/firebase_credentials.json  ← Firebase key
data/csv/                      ← Your product CSVs
compressed_selected_images/    ← Product images
_old_files/                    ← Can delete this
```

---

## 💡 Tips

- Always **Test Connection** before uploading
- Use **Image Selector** (port 5001) to manage images
- Click directly on prices to quick-edit them
- Check the upload log if something fails
