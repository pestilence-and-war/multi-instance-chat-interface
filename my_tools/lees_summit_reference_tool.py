import json
import math
import random
import requests
import os
import difflib
from dotenv import load_dotenv

# Load environment variables (for TAVILY_API_KEY)
load_dotenv()

# Directory path relative to this tool file (using the enriched version)
DIRECTORY_PATH = os.path.join(os.path.dirname(__file__), "resources", "enriched_ls_directory.json")

def lees_summit_reference_tool(lat: float = None, lon: float = None, address: str = None, business_name: str = None, location_type: str = None, instance=None) -> str:
    """
    Provides factual location details for Lee's Summit, MO to assist in scenario generation.
    Can be used by entering an address, coordinates (lat/lon), or a fuzzy business name.
    It uses a local directory of businesses first, then falls back to web/map search.
    
    @param lat (number): Optional latitude to look up.
    @param lon (number): Optional longitude to look up.
    @param address (string): Optional address to look up.
    @param business_name (string): Optional name or type of business/location.
    @param location_type (string): Deprecated. Use business_name instead.
    @param instance (object): INTERNAL. Provides access to the calling agent's state.
    """
    user_agent = "criticall_scenario_curator_v4"
    tavily_key = os.getenv("TAVILY_API_KEY")
    lat_bounds = (38.8100, 39.0120)
    lon_bounds = (-94.4500, -94.2500)

    # Use business_name or fallback to deprecated location_type
    business_name = business_name or location_type

    # 1. Load Local Directory
    local_data = []
    if os.path.exists(DIRECTORY_PATH):
        try:
            with open(DIRECTORY_PATH, 'r') as f:
                local_data = json.load(f)
        except:
            pass

    poi_name = None
    final_address = "UNKNOWN"
    phone = ""
    category = "Business"
    found_local = False

    # 2. Search Logic
    if lat is None or lon is None:
        # A. Try Local Directory First for Business Name
        if business_name:
            # Simple substring match
            matches = [b for b in local_data if business_name.lower() in b.get('name', '').lower()]
            if not matches:
                # Advanced fuzzy matching
                names = [b.get('name', '') for b in local_data if b.get('name')]
                best_names = difflib.get_close_matches(business_name, names, n=1, cutoff=0.5)
                if best_names:
                    matches = [b for b in local_data if b.get('name') == best_names[0]]
            
            if matches:
                target = random.choice(matches)
                lat, lon = target.get('lat'), target.get('lon')
                poi_name = target.get('name')
                final_address = target.get('address', "UNKNOWN")
                phone = target.get('phone', "")
                category = target.get('category', "Business")
                found_local = True

        # B. Try Local Directory First for Address
        if not found_local and address:
            # Simple substring match
            matches = [b for b in local_data if b.get('address') and address.lower() in b['address'].lower()]
            if not matches:
                # Advanced fuzzy matching for address
                addresses = [b.get('address', '') for b in local_data if b.get('address')]
                best_addresses = difflib.get_close_matches(address, addresses, n=1, cutoff=0.6)
                if best_addresses:
                    matches = [b for b in local_data if b.get('address') == best_addresses[0]]
            
            if matches:
                target = random.choice(matches)
                lat, lon = target.get('lat'), target.get('lon')
                poi_name = target.get('name')
                final_address = target.get('address', "UNKNOWN")
                phone = target.get('phone', "")
                category = target.get('category', "Business")
                found_local = True

        # C. Fallback to Web Search for Business Name
        if not found_local and business_name and (lat is None or lon is None) and tavily_key:
            try:
                search_query = f"{business_name} Lee's Summit, MO address"
                resp = requests.post("https://api.tavily.com/search", json={"api_key": tavily_key, "query": search_query, "search_depth": "basic", "max_results": 1}, timeout=5)
                if resp.status_code == 200:
                    geo_resp = requests.get("https://nominatim.openstreetmap.org/search", params={"q": f"{business_name} Lee's Summit MO", "format": "json", "limit": 1}, headers={"User-Agent": user_agent}, timeout=5)
                    if geo_resp.status_code == 200:
                        data = geo_resp.json()
                        if data:
                            lat, lon = float(data[0]['lat']), float(data[0]['lon'])
                            poi_name = data[0].get('display_name', "").split(',')[0].strip().upper()
            except:
                pass

        # D. Fallback to Geocoding for Address
        if not found_local and address and (lat is None or lon is None):
            try:
                geo_resp = requests.get("https://nominatim.openstreetmap.org/search", params={"q": f"{address} Lee's Summit MO", "format": "json", "limit": 1}, headers={"User-Agent": user_agent}, timeout=5)
                if geo_resp.status_code == 200:
                    data = geo_resp.json()
                    if data:
                        lat, lon = float(data[0]['lat']), float(data[0]['lon'])
                        # We don't set final_address here; Step 3 will resolve it via reverse geocoding for better formatting.
            except:
                pass

        # E. Final Fallback: Random Point in Lee's Summit
        if lat is None or lon is None:
            lat = random.uniform(lat_bounds[0], lat_bounds[1])
            lon = random.uniform(lon_bounds[0], lon_bounds[1])

    # 3. Final Address & Metadata Refinement
    if final_address == "UNKNOWN":
        try:
            url = "https://nominatim.openstreetmap.org/reverse"
            params = {"lat": lat, "lon": lon, "format": "json", "addressdetails": 1}
            headers = {"User-Agent": user_agent}
            resp = requests.get(url, params=params, headers=headers, timeout=5)
            if resp.status_code == 200:
                data = resp.json()
                addr = data.get("address", {})
                house_number = addr.get("house_number", "")
                road = addr.get("road", "UNKNOWN ROAD")
                final_address = f"{house_number} {road}, LEE'S SUMMIT, MO".strip().upper()
                if not poi_name:
                    poi_name = (addr.get('amenity') or addr.get('shop') or addr.get('leisure') or "UNKNOWN").upper()
        except:
            pass

    # 4. Spatial References (Landmarks from Local Directory)
    spatial_refs = []
    if lat and lon:
        # Check local directory for neighbors within ~800m
        for b in local_data:
            if not b.get('lat') or not b.get('lon'): continue
            if b['name'] == poi_name: continue
            
            d_lat_rad = math.radians(b['lat'] - lat)
            d_lon_rad = math.radians(b['lon'] - lon)
            a = math.sin(d_lat_rad/2)**2 + math.cos(math.radians(lat)) * math.cos(math.radians(b['lat'])) * math.sin(d_lon_rad/2)**2
            dist_m = 6371000 * 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))
            
            if dist_m < 800:
                y_b = math.sin(d_lon_rad) * math.cos(math.radians(b['lat']))
                x_b = math.cos(math.radians(lat)) * math.sin(math.radians(b['lat'])) - math.sin(math.radians(lat)) * math.cos(math.radians(b['lat'])) * math.cos(d_lon_rad)
                bearing = (math.degrees(math.atan2(y_b, x_b)) + 360) % 360
                directions = ["North", "Northeast", "East", "Southeast", "South", "Southwest", "West", "Northwest"]
                dir_str = directions[int((bearing + 22.5) // 45) % 8]
                blocks = round(dist_m / 120)
                dist_str = "right next to" if blocks == 0 else f"{blocks} block{'s' if blocks > 1 else ''} {dir_str} of"
                spatial_refs.append({"name": b['name'], "ref": f"{dist_str} the {b['name']}", "dist": dist_m})
        
        spatial_refs.sort(key=lambda x: x['dist'])
        spatial_refs = [r['ref'] for r in spatial_refs[:8]]

    return json.dumps({
        "status": "success",
        "data": {
            "lat": lat, "lon": lon,
            "address": final_address,
            "poi_name": poi_name,
            "category": category,
            "phone": phone,
            "spatial_references": spatial_refs
        }
    }, indent=2)
