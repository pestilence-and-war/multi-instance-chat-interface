import requests
import json
import os
import time

def enrich_directory():
    current_dir = os.path.dirname(os.path.abspath(__file__))
    input_path = os.path.join(current_dir, "my_tools", "resources", "ls_directory.json")
    output_path = os.path.join(current_dir, "my_tools", "resources", "enriched_ls_directory.json")
    
    if not os.path.exists(input_path):
        print(f"Error: Base directory not found at {input_path}")
        return

    with open(input_path, 'r') as f:
        directory = json.load(f)
    
    for item in directory:
        item['type'] = 'business'

    lat_min, lon_min, lat_max, lon_max = 38.8100, -94.4500, 39.0120, -94.2500
    overpass_url = "https://overpass-api.de/api/interpreter"
    
    # Combined query for better performance and less chance of 504
    query = f"""
    [out:json][timeout:60];
    (
      node["amenity"~"police|fire_station|hospital|ambulance_station|school|library|university"]({lat_min},{lon_min},{lat_max},{lon_max});
      way["amenity"~"police|fire_station|hospital|ambulance_station|school|library|university"]({lat_min},{lon_min},{lat_max},{lon_max});
      node["leisure"~"park|playground"]({lat_min},{lon_min},{lat_max},{lon_max});
      way["leisure"~"park|playground"]({lat_min},{lon_min},{lat_max},{lon_max});
    );
    out center;
    """

    print("Requesting landmarks from Overpass (this may take a moment)...")
    
    max_retries = 3
    elements = []
    for i in range(max_retries):
        try:
            resp = requests.get(overpass_url, params={'data': query}, timeout=90)
            if resp.status_code == 200:
                elements = resp.json().get('elements', [])
                print(f"Successfully retrieved {len(elements)} landmark elements.")
                break
            else:
                print(f"Attempt {i+1} failed with status {resp.status_code}. Retrying in 5s...")
                time.sleep(5)
        except Exception as e:
            print(f"Attempt {i+1} error: {e}. Retrying in 5s...")
            time.sleep(5)

    if not elements:
        print("Failed to retrieve landmarks after retries.")
        return

    # Map tags to our internal types
    emergency_tags = ['police', 'fire_station', 'hospital', 'ambulance_station']
    education_tags = ['school', 'library', 'university']
    leisure_tags = ['park', 'playground']

    new_entries = []
    seen_names = {item['name'].upper() for item in directory}

    for el in elements:
        tags = el.get('tags', {})
        name = tags.get('name')
        if not name or name.upper() in seen_names: continue
        
        lat = el.get('lat') or el.get('center', {}).get('lat')
        lon = el.get('lon') or el.get('center', {}).get('lon')
        
        amenity = tags.get('amenity')
        leisure = tags.get('leisure')
        
        entry_type = 'business'
        if amenity in emergency_tags: entry_type = 'emergency'
        elif amenity in education_tags: entry_type = 'education'
        elif leisure in leisure_tags: entry_type = 'leisure'

        street = tags.get('addr:street', 'OFFICIAL RECORD')
        hn = tags.get('addr:housenumber', '')
        full_addr = f"{hn} {street}, LEE'S SUMMIT, MO".strip().upper()
        
        new_entries.append({
            "name": name,
            "address": full_addr,
            "street": street.upper(),
            "city": "LEE'S SUMMIT",
            "state": "MO",
            "zip": tags.get('addr:postalcode', ''),
            "category": (amenity or leisure or entry_type).capitalize(),
            "phone": tags.get('phone', ''),
            "lat": lat,
            "lon": lon,
            "type": entry_type
        })
        seen_names.add(name.upper())

    final_directory = directory + new_entries
    with open(output_path, 'w') as f:
        json.dump(final_directory, f, indent=2)
    
    print(f"\nEnrichment Complete! Total entries: {len(final_directory)} (Added {len(new_entries)} landmarks)")

if __name__ == "__main__":
    enrich_directory()
