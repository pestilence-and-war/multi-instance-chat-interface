import requests
from bs4 import BeautifulSoup
import json
import time
from geopy.geocoders import Nominatim
from geopy.exc import GeocoderTimedOut
import os

def seed_directory(limit=None):
    url = "https://gz.lschamber.com/directory/FindStartsWith?term=%23%21"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
    }
    
    print(f"Fetching directory from {url}...")
    try:
        response = requests.get(url, headers=headers, timeout=30)
        response.raise_for_status()
    except Exception as e:
        print(f"Error fetching directory: {e}")
        return

    soup = BeautifulSoup(response.content, 'html.parser')
    cards = soup.find_all('div', class_='gz-directory-card-body')
    
    print(f"Found {len(cards)} potential business cards. Filtering...")
    
    ls_businesses = []
    geocoder = Nominatim(user_agent="ls_directory_seeder_v1")
    address_cache = {} 

    # Known Lee's Summit Zip Codes
    LS_ZIPS = ["64081", "64082", "64083", "64086", "64063", "64064"]
    
    count = 0
    for card in cards:
        if limit and count >= limit:
            break
            
        try:
            # 1. Extract Name
            name_tag = card.find('h5', class_='gz-card-title')
            name = name_tag.get_text(strip=True) if name_tag else "UNKNOWN"
            
            # 2. Extract Address Details
            addr_tag = card.find('li', class_='gz-card-address')
            if not addr_tag: continue
            
            street = addr_tag.find('span', itemprop='streetAddress')
            city = addr_tag.find('span', itemprop='addressLocality')
            state = addr_tag.find('span', itemprop='addressRegion')
            zip_code = addr_tag.find('span', itemprop='postalCode')
            
            street_text = street.get_text(strip=True) if street else ""
            city_text = city.get_text(strip=True) if city else ""
            state_text = state.get_text(strip=True) if state else "MO"
            zip_text = zip_code.get_text(strip=True) if zip_code else ""
            
            # 3. Filter for Lee's Summit Only
            if "lee" not in city_text.lower():
                continue
            
            # Fix "MD" typo or other state errors if zip is in LS
            if zip_text in LS_ZIPS:
                state_text = "MO"
            
            full_address = f"{street_text}, {city_text}, {state_text} {zip_text}".upper()
            
            # 4. Extract Category & Phone
            desc_tag = card.find('li', class_='gz-card-description')
            category = desc_tag.get_text(strip=True) if desc_tag else "Business"
            
            phone_tag = card.find('li', class_='gz-card-phone')
            phone = phone_tag.find('span', itemprop='telephone').get_text(strip=True) if phone_tag else ""
            
            # 5. Geocode
            lat, lon = None, None
            if full_address in address_cache:
                lat, lon = address_cache[full_address]
            else:
                print(f"[{count+1}] Geocoding: {name} at {full_address}...")
                try:
                    time.sleep(1.1)
                    location = geocoder.geocode(f"{street_text}, Lee's Summit, MO {zip_text}")
                    if location:
                        lat, lon = location.latitude, location.longitude
                        address_cache[full_address] = (lat, lon)
                except Exception as e:
                    print(f"Error geocoding {name}: {e}")

            ls_businesses.append({
                "name": name,
                "address": full_address,
                "street": street_text.upper(),
                "city": "LEE'S SUMMIT",
                "state": "MO",
                "zip": zip_text,
                "category": category,
                "phone": phone,
                "lat": lat,
                "lon": lon
            })
            count += 1
            
        except Exception as e:
            print(f"Error processing card: {e}")
            continue

    # Save to JSON in the resources directory
    output_path = os.path.join(os.path.dirname(__file__), "my_tools", "resources", "ls_directory.json")
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, 'w') as f:
        json.dump(ls_businesses, f, indent=2)
    
    print(f"\nSeeding Complete! Saved {len(ls_businesses)} businesses to {output_path}")

if __name__ == "__main__":
    seed_directory() # Process all businesses
