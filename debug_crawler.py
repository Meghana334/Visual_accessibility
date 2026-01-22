import asyncio
import base64
from playwright.async_api import async_playwright

async def download_resource(page, url, output_path):
    print(f"DEBUG: Downloading {url}")
    # Strategy 1: page.request
    try:
        response = await page.request.get(url)
        print(f"DEBUG: page.request status: {response.status}")
        if response.status == 200:
            data = await response.body()
            with open(output_path, "wb") as f:
                f.write(data)
            return True
        else:
             print(f"DEBUG: page.request body: {await response.text()}")
    except Exception as e:
        print(f"DEBUG: page.request failed: {e}")

    # Strategy 2: Fetch
    try:
        print(f"DEBUG: Attempting fetch...")
        base64_data = await page.evaluate(f"""async (url) => {{
            const response = await fetch(url);
            console.log("Fetch status:", response.status);
            if (!response.ok) throw new Error(response.status + " " + response.statusText);
            const blob = await response.blob();
            return new Promise((resolve, reject) => {{
                const reader = new FileReader();
                reader.onloadend = () => resolve(reader.result);
                reader.onerror = reject;
                reader.readAsDataURL(blob);
            }});
        }}""", url)

        if "base64," in base64_data:
            base64_data = base64_data.split("base64,")[1]
            
        data = base64.b64decode(base64_data)
        with open(output_path, "wb") as f:
            f.write(data)
        print("DEBUG: Fetch success")
        return True
    except Exception as e:
        print(f"DEBUG: Fetch failed: {e}")
        return False

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page(
             user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36",
             viewport={"width": 1920, "height": 1080}
        )
        url = "https://www.kao.com/global/en/"
        print(f"Navigating to {url}")
        await page.goto(url, wait_until="networkidle")
        
        # Scroll a bit
        await page.evaluate("window.scrollTo(0, 500)")
        await asyncio.sleep(2)
        
        selector = "img"
        elements = await page.query_selector_all(selector)
        print(f"Found {len(elements)} images")
        
        count = 0
        for el in elements:
             if not await el.is_visible(): continue
             
             src = await el.evaluate("el => el.src")
             if src and "jpg" in src:
                 print(f"Found candidate: {src}")
                 success = await download_resource(page, src, "debug_image.jpg")
                 if success:
                     print("SUCCESSFULLY DOWNLOADED JPG")
                     break
                 else:
                     print("FAILED TO DOWNLOAD JPG")
                     count += 1
                     if count > 2: break # Try 3 images
                     
        await browser.close()

if __name__ == "__main__":
    asyncio.run(main())
