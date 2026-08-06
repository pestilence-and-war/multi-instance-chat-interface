import json
import os
import requests
import time
import logging
from typing import Optional
from chat_manager import chat_manager

logger = logging.getLogger(__name__)

def inspect_image_url(url: str, query: str = "Describe this image in detail, focusing on style, colors, and subject matter.", instance=None) -> str:
    """
    (High-Cost) Analyzes an image using the current model's vision capabilities.
    Supports both local file paths and remote URLs.
    
    @param url (string): The direct URL or local project-relative path to the image file. REQUIRED.
    @param query (string): The question or instruction for the vision analysis.
    @param instance (object): INTERNAL. The calling ChatInstance. DO NOT provide this manually.
    """
    logger.info(f"Inspecting image: {url}")
    
    # 1. Inherit Model and Provider from parent
    if instance and instance.api_client:
        provider_name = instance.api_client_class_name.replace('Client', '')
        model_name = instance.selected_model
    else:
        provider_name = "Ollama"
        model_name = "gemma4:26b"
        logger.warning("No parent instance found for vision. Falling back to defaults.")

    temp_image_path = None
    final_image_path = None
    spec_instance = None
    
    try:
        # 2. Determine if URL or Local Path
        is_url = url.startswith(('http://', 'https://'))
        
        if is_url:
            response = requests.get(url, timeout=15, stream=True)
            response.raise_for_status()
            
            content_type = response.headers.get('Content-Type', '').lower()
            if 'image' not in content_type:
                return json.dumps({
                    "status": "error", 
                    "message": f"The URL provided is not a direct image (Content-Type: {content_type})."
                })

            upload_folder = 'chat_sessions'
            if not os.path.exists(upload_folder):
                os.makedirs(upload_folder)
                
            ext = url.split('.')[-1].split('?')[0].lower()
            if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                ext = 'jpg'
            
            filename = f"vision_tmp_{int(time.time()*1000)}.{ext}"
            temp_image_path = os.path.join(upload_folder, filename)
            
            with open(temp_image_path, 'wb') as f:
                f.write(response.content)
            final_image_path = temp_image_path
        else:
            # Handle Local Path with Fuzzy Resolution
            from my_tools.path_security import _get_project_root
            project_root = _get_project_root()
            
            # Normalize and check direct path first
            potential_path = os.path.abspath(os.path.join(project_root, url.replace('/', os.sep)))
            
            if not os.path.exists(potential_path):
                # FUZZY RESOLUTION: If direct path fails, search for the filename in the project
                filename_only = os.path.basename(url)
                logger.info(f"Direct path failed for {url}. Searching for {filename_only} in {project_root}")
                
                found_match = None
                for root, _, files in os.walk(project_root):
                    if filename_only in files:
                        found_match = os.path.join(root, filename_only)
                        break
                
                if found_match:
                    logger.info(f"Fuzzy match found: {found_match}")
                    final_image_path = found_match
                else:
                    return json.dumps({"status": "error", "message": f"Local image file not found: {url}"})
            else:
                final_image_path = potential_path
            
            filename = os.path.basename(final_image_path)
            ext = filename.split('.')[-1].lower()

        # 3. Create a temporary ChatInstance for the vision call
        spec_instance = chat_manager.create_instance(provider_name=provider_name, caller="Vision")
        if not spec_instance:
             return json.dumps({"status": "error", "message": "Failed to create vision instance."})

        spec_instance.name = "VISION_INSPECTOR"
        spec_instance.set_config(
            system_prompt="You are a Vision Analyst. Analyze the image and answer the user's query with technical precision.",
            model=model_name,
            temp=0.1
        )
        
        # 4. Attach the image
        file_info = {
            'filename': filename,
            'path': final_image_path,
            'mimetype': f'image/{ext}' if ext != 'jpg' else 'image/jpeg'
        }
        spec_instance._latest_uploaded_files = [file_info]
        
        # 5. Execute the vision task
        result = spec_instance.execute_headless_turn(query)
        
        if result['status'] == 'success':
            return json.dumps({
                "status": "success",
                "analysis": result['content'],
                "path": url
            }, indent=2)
        else:
            return json.dumps({"status": "error", "message": result['content']}, indent=2)

    except Exception as e:
        logger.error(f"Vision Error: {e}")
        return json.dumps({"status": "error", "message": str(e)})
    finally:
        if spec_instance:
            chat_manager.remove_instance(spec_instance.instance_id, delete_file=True)
        if temp_image_path and os.path.exists(temp_image_path):
            try:
                os.remove(temp_image_path)
            except: pass
