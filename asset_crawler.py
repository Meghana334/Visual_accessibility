import argparse
import asyncio
import hashlib
import json
import os
import re
from urllib.parse import urlparse
from playwright.async_api import async_playwright

def get_url_slug(url):
    parsed = urlparse(url)
    slug = parsed.netloc + parsed.path
    slug = re.sub(r'[^a-zA-Z0-9]', '_', slug)
    return slug.strip('_')

def get_filename(url, content_hint=""):
    """
    Generate a filename based on the URL or content hash.
    url: The src URL (if available)
    content_hint: A string to hash if URL is missing or data URI
    """
    if url and not url.startswith('data:'):
        # Use basename of URL if possible, keeping extension
        path = urlparse(url).path
        name = os.path.basename(path)
        if '.' in name:
            return name
        # Fallback to hash if no extension or weird name
        return hashlib.md5(url.encode()).hexdigest() + ".png"
    
    # Check if data URI
    if url and url.startswith('data:'):
        # Hash the data URI
        return hashlib.md5(url.encode()).hexdigest() + ".png" # Assume PNG for data URI screenshots

    # Fallback for Elements without src (purely content based)
    return hashlib.md5(content_hint.encode()).hexdigest() + ".png"

async def analyze_element(element, page):
    """
    Analyzes a single element (img, svg, button, input) and returns its classification and capture data.
    """
    tag_name = await element.evaluate("el => el.tagName.toLowerCase()")
    
    # Common Attributes
    alt_text = await element.get_attribute("alt")
    aria_label = await element.get_attribute("aria-label")
    aria_labelledby = await element.get_attribute("aria-labelledby")
    role = await element.get_attribute("role")
    aria_hidden = await element.get_attribute("aria-hidden")
    
    parent_link = await element.evaluate("el => el.closest('a') !== null")
    parent_button = await element.evaluate("el => el.closest('button') !== null")
    has_click_handler = await element.evaluate("el => el.onclick !== null || el.getAttribute('onclick') !== null") # Basic check
    
    # Classification Logic
    classification = "unknown"
    sub_category = "unknown" # informative, decorative, logo, icon, button, background

    is_functional = parent_link or parent_button or has_click_handler
    has_accessible_name = bool(alt_text) or bool(aria_label) or bool(aria_labelledby)
    
    if tag_name == 'button' or (tag_name == 'input' and await element.get_attribute('type') == 'button'):
         sub_category = "buttons"
         classification = "interactive"
         
    elif tag_name == 'img' or tag_name == 'input': # input type=image
        if is_functional:
             # Functional Image
             sub_category = "images/informative"
             classification = "informative"
        else:
            if not has_accessible_name and (alt_text == "" or role == "presentation" or aria_hidden == "true"):
                sub_category = "images/decorative"
                classification = "decorative"
            elif has_accessible_name:
                sub_category = "images/informative" # Informative because it has content
                classification = "informative"
            else:
                # Missing alt, but not explicitly hidden -> Potentially informative but broken?
                # For now, put in informative_candidates or generic images
                sub_category = "images/informative" 
                classification = "uncategorized" # Needs human check
                
    elif tag_name == 'svg':
        if is_functional:
            sub_category = "icons" # Likely an icon
            classification = "informative"
        elif has_accessible_name:
             sub_category = "icons" # Or logo, hard to tell without heuristic
             classification = "informative"
        else:
             sub_category = "images/decorative"
             classification = "decorative"
             
    # Refine Logos (Simple Heuristic)
    classes = await element.get_attribute("class") or ""
    ids = await element.get_attribute("id") or ""
    src = await element.get_attribute("src") or ""
    
    if "logo" in classes.lower() or "logo" in ids.lower() or "logo" in src.lower():
        sub_category = "logos"
        classification = "branding"

    return {
        "tag": tag_name,
        "classification": classification,
        "sub_category": sub_category,
        "attributes": {
            "alt": alt_text,
            "aria-label": aria_label,
            "role": role
        },
        "functional": is_functional,
        "src": src  # Added src to data
    }


import base64

async def download_resource(page, url, output_path):
    """
    Downloads a resource from a URL to the specified path.
    Tries page.request first, then falls back to page.evaluate(fetch).
    Returns True if successful, False otherwise.
    """
    # Strategy 1: page.request (Server-side from Playwright context)
    try:
        response = await page.request.get(url)
        if response.status == 200:
            data = await response.body()
            with open(output_path, "wb") as f:
                f.write(data)
            return True
        else:
            print(f"page.request failed for {url}: Status {response.status}")
    except Exception as e:
        print(f"page.request error for {url}: {e}")

    # Strategy 2: page.evaluate fetch (Client-side context)
    try:
        print(f"Attempting fetch fallback for {url}")
        # Fetch blob and convert to base64
        base64_data = await page.evaluate(f"""async (url) => {{
            const response = await fetch(url);
            if (!response.ok) throw new Error(response.statusText);
            const blob = await response.blob();
            return new Promise((resolve, reject) => {{
                const reader = new FileReader();
                reader.onloadend = () => resolve(reader.result);
                reader.onerror = reject;
                reader.readAsDataURL(blob);
            }});
        }}""", url)
        
        # Remove header "data:image/jpeg;base64,"
        if "base64," in base64_data:
            base64_data = base64_data.split("base64,")[1]
            
        data = base64.b64decode(base64_data)
        with open(output_path, "wb") as f:
            f.write(data)
        print(f"Fetch fallback successful for {url}")
        return True
    except Exception as e:
        print(f"Fetch fallback failed for {url}: {e}")
        return False

# Removed process_background_images function as requested

async def scroll_to_bottom(page):
    """
    Scrolls to the bottom of the page to trigger lazy loading.
    """
    print("Scrolling to trigger lazy loading...")
    last_height = await page.evaluate("document.body.scrollHeight")
    while True:
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await page.wait_for_timeout(2000) # Wait for load
        new_height = await page.evaluate("document.body.scrollHeight")
        if new_height == last_height:
            break
        last_height = new_height
    # Scroll back up to top to ensure visibility of top elements
    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(1000)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True, help="URL to crawl")
    args = parser.parse_args()
    
    url = args.url
    if not url.startswith('http'):
        url = 'https://' + url
        
    slug = get_url_slug(url)
    output_dir = os.path.join("output", slug)
    
    # Create Directories
    # Removed "backgrounds" from categories
    categories = ["images/informative", "images/decorative", "logos", "icons", "buttons"]
    for cat in categories:
        os.makedirs(os.path.join(output_dir, cat), exist_ok=True)
        
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)

        page = await browser.new_page(
             user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36",
             viewport={"width": 1920, "height": 1080}
        )
        try:
            # Try networkidle with 60s timeout
            await page.goto(url, wait_until="networkidle", timeout=60000)
        except Exception as e:
            print(f"Networkidle timeout, retrying with 'load' state: {e}")
            try:
                 await page.goto(url, wait_until="load", timeout=60000)
            except Exception as e2:
                 print(f"Error loading page: {e2}")
                 await browser.close()
                 return
        
        # Trigger Lazy Loading
        await scroll_to_bottom(page)


        report = []
        
        # 0. Capture Full Page Screenshot
        try:
            full_page_path = os.path.join(output_dir, "full_page.png")
            await page.screenshot(path=full_page_path, full_page=True)
            print(f"Saved Full Page Screenshot: {full_page_path}")
        except Exception as e:
            print(f"Error capturing full page: {e}")

        # 1. Select standard assets
        selector = "img, svg, input[type='image'], button, [role='img']"
        elements = await page.query_selector_all(selector)
        
        print(f"Found {len(elements)} elements to analyze.")
        
        for i, el in enumerate(elements):
            try:
                if not await el.is_visible():
                    continue
                    
                data = await analyze_element(el, page)
                sub_cat = data['sub_category']
                src = data.get('src', "")
                
                # Determine strategy: Download if Src and Image/Input, else Screenshot
                # Note: SVGs with src can be downloaded. Inline SVGs must be screenshot.
                
                download_success = False
                filepath = ""
                
                if src and src.startswith("http") and (data['tag'] == 'img' or data['tag'] == 'input'):
                    # Try download
                    path_obj = urlparse(src).path
                    base_name = os.path.basename(path_obj)
                    if not base_name or "." not in base_name:
                         # Try to guess extension from header or just default?
                         # For now default to jpg if seemingly mostly photos, but let's be safe with unique name
                         base_name = hashlib.md5(src.encode()).hexdigest() + ".jpg"
                    
                    # Sanitize filename
                    base_name = re.sub(r'[^a-zA-Z0-9\._-]', '_', base_name)
                    
                    # Prevent overwriting same filename from different folders or collisions
                    # Add hash prefix
                    safe_name = f"{i}_{base_name}"
                    filepath = os.path.join(output_dir, sub_cat, safe_name)
                    
                    download_success = await download_resource(page, src, filepath)
                
                if not download_success:
                    # Fallback to screenshot (PNG)
                    # Use tag index + src hash for uniqueness
                    # If it was a failed download, we might still want to capture what it looks like
                    safe_name = get_filename(src, content_hint=f"{data['tag']}_{i}")
                    if not safe_name.endswith('.png'):
                        safe_name += ".png"
                        
                    filepath = os.path.join(output_dir, sub_cat, safe_name)
                    await el.screenshot(path=filepath)
                
                data['file_path'] = filepath
                report.append(data)
                print(f"Saved {sub_cat}: {filepath}")
                
            except Exception as e:
                print(f"Error processing element {i}: {e}")

        # 2. Background Images
        # bg_results = await process_background_images(page, output_dir)
        # report.extend(bg_results)

        # Save Report
        with open(os.path.join(output_dir, "report.json"), "w") as f:
            json.dump(report, f, indent=2)
            
        print(f"Done. Report saved to {os.path.join(output_dir, 'report.json')}")
        await browser.close()

if __name__ == "__main__":
    asyncio.run(main())
