from flask import Flask, render_template, request, Response, stream_with_context, jsonify, session, url_for, send_from_directory
import json
import queue
import time
import os
import sys
import re
import threading
import subprocess
import datetime
from chat_manager import chat_manager, API_CLIENT_CLASSES, DEFAULT_PROVIDER
from chat_instance import ChatInstance
from utils import markdown_to_html, format_timestamp
import utils
import dotenv
import importlib
import importlib.util

# --- Persona Integration ---
# Import the module directly, not a class
from my_tools import persona_manager
from my_tools.codebase_manager import _CodebaseManager

dotenv.load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", os.urandom(24))

# --- Project Root Configuration ---
CONFIG_FILE = "project_config.json"
# Default workspace for project navigation
_default_ws = r"C:\sandboxedWorkSpaces"
if not os.path.exists(_default_ws):
    _default_ws = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKSPACE_DIR = os.environ.get("WORKSPACE_ROOT", _default_ws)
monitor_process = None


def _activate_project_root(new_root: str) -> tuple[bool, str]:
    """
    Activates a target project directory as CODEBASE_DB_PATH, resets DB connections,
    and persists project_config.json. Returns (changed_or_ok, status_message).
    """
    global monitor_process
    if not new_root:
        return False, "No path provided."

    resolved_root = os.path.abspath(new_root)
    if not os.path.isdir(resolved_root):
        return False, f"Directory '{resolved_root}' does not exist."

    current_root = os.path.abspath(os.environ.get("CODEBASE_DB_PATH", "")) if os.environ.get("CODEBASE_DB_PATH") else ""
    os.environ["CODEBASE_DB_PATH"] = resolved_root

    try:
        _CodebaseManager.reset_connections()
    except Exception as e:
        print(f"Warning: Failed to reset codebase manager connections: {e}")

    try:
        app_dir = os.path.dirname(os.path.abspath(__file__))
        config_path = os.path.join(app_dir, CONFIG_FILE)
        with open(config_path, 'w', encoding='utf-8') as f:
            json.dump({'project_root': resolved_root}, f)
    except Exception as e:
        print(f"Warning: Could not persist project_config.json: {e}")

    monitor_msg = ""
    if current_root.lower() != resolved_root.lower():
        if monitor_process is not None and monitor_process.poll() is None:
            monitor_process.terminate()
            monitor_process = None
            monitor_msg = " (Monitor stopped for previous workspace)"

    return True, f"Active workspace: {os.path.basename(resolved_root)}{monitor_msg}"


@app.route('/api/workspace/list', methods=['GET'])
def list_workspace_projects():
    """Lists subdirectories in the workspace for the navigation dropdown."""
    try:
        if not os.path.exists(WORKSPACE_DIR):
            os.makedirs(WORKSPACE_DIR, exist_ok=True)
            
        projects = [d for d in os.listdir(WORKSPACE_DIR) if os.path.isdir(os.path.join(WORKSPACE_DIR, d))]
        projects.sort()
        
        # Get the current root to mark as selected
        current_root = os.environ.get("CODEBASE_DB_PATH", "").replace("\\", "/").rstrip("/")
        
        html = '<option value="">-- Select Project --</option>'
        for p in projects:
            full_path = os.path.join(WORKSPACE_DIR, p).replace("\\", "/").rstrip("/")
            # Compare normalized paths
            is_selected = "selected" if full_path.lower() == current_root.lower() else ""
            html += f'<option value="{full_path}" {is_selected}>📁 {p}</option>'
        return html
    except Exception as e:
        return f'<option value="">Error: {str(e)}</option>'

@app.route('/api/workspace/create', methods=['POST'])
def create_workspace_project():
    """Creates a new folder in the workspace, activates it, and refreshes the list."""
    new_name = request.form.get('new_project_name', '').strip()
    if not new_name:
        return "<span class='text-red-500'>Name required.</span>", 400
        
    # Basic sanitization
    new_name = "".join(c for c in new_name if c.isalnum() or c in (' ', '-', '_')).strip()
    if not new_name:
        return "<span class='text-red-500'>Invalid name.</span>", 400
        
    target_path = os.path.join(WORKSPACE_DIR, new_name)
    try:
        if os.path.exists(target_path):
            return f"<span class='text-red-500'>'{new_name}' already exists.</span>", 409
            
        os.makedirs(target_path)
        _activate_project_root(target_path)
        
        # Trigger refresh of the select dropdown via HX-Trigger header
        resp = Response(f"<span class='text-emerald-500 font-medium'>Created & activated {new_name}</span>")
        resp.headers['HX-Trigger'] = json.dumps({
            "refreshProjectList": {},
            "refreshSidebar": {},
            "projectChanged": {"project_root": target_path.replace("\\", "/"), "project_name": new_name}
        })
        return resp
    except Exception as e:
        return f"<span class='text-red-500'>Error: {str(e)}</span>", 500

def load_project_root():
    """Loads the target project root from config file if available."""
    app_dir = os.path.dirname(os.path.abspath(__file__))
    config_path = os.path.join(app_dir, CONFIG_FILE)

    if os.path.exists(config_path):
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
                root = config.get('project_root')
                if root and os.path.isdir(root):
                    print(f"Setting target project root to: {root}")
                    os.environ["CODEBASE_DB_PATH"] = os.path.abspath(root)
                    return
        except Exception as e:
            print(f"Error loading project config: {e}")

    if "CODEBASE_DB_PATH" not in os.environ:
        os.environ["CODEBASE_DB_PATH"] = app_dir

# Load project root before initializing chat_manager
load_project_root()

# --- Jinja Filters & Context ---
@app.template_filter('markdown')
def markdown_filter(s):
    return markdown_to_html(s or "")

@app.template_filter('format_time')
def format_time_filter(s):
    return format_timestamp(s)

@app.context_processor
def inject_global_context():
    # Use the env var as the source of truth for the UI
    current_root = os.environ.get("CODEBASE_DB_PATH", os.getcwd()).replace("\\", "/")
    current_project_name = os.path.basename(current_root.rstrip("/")) or current_root
    has_project_db = os.path.exists(os.path.join(current_root, "project_context.db"))
    has_project_journal = os.path.exists(os.path.join(current_root, "project_journal.json"))
    return dict(
        utils=utils,
        API_CLIENT_CLASSES=API_CLIENT_CLASSES,
        DEFAULT_PROVIDER=DEFAULT_PROVIDER,
        providers=list(API_CLIENT_CLASSES.keys()),
        available_personas=json.loads(persona_manager.list_personas()).get('personas', []),
        current_project_root=current_root,
        current_project_name=current_project_name,
        has_project_db=has_project_db,
        has_project_journal=has_project_journal
    )

# === Main Routes ===

@app.route('/config/project-root', methods=['POST'])
def set_project_root():
    new_root = request.form.get('project_root')
    if not new_root:
        return "<span class='text-red-500'>Error: No path provided.</span>", 400

    ok, msg = _activate_project_root(new_root)
    if not ok:
        return f"<span class='text-red-500'>Error: {msg}</span>", 400

    resolved_norm = os.environ.get("CODEBASE_DB_PATH", "").replace("\\", "/")
    proj_name = os.path.basename(resolved_norm.rstrip("/")) or resolved_norm
    resp = Response(f"<span class='text-emerald-500 font-medium'>✓ {msg}</span>")
    resp.headers['HX-Trigger'] = json.dumps({
        "refreshSidebar": {},
        "refreshProjectList": {},
        "projectChanged": {"project_root": resolved_norm, "project_name": proj_name}
    })
    return resp

@app.route('/project/build-db', methods=['POST'])
def build_project_db():
    # Return the UI-blocking modal template
    modal_html = """
    <div id="db-build-modal" class="fixed inset-0 bg-black/75 z-50 flex items-center justify-center p-4">
        <div class="bg-gray-800 border border-gray-700 text-white rounded-lg shadow-2xl max-w-2xl w-full p-6 relative">
            <h3 class="text-lg font-bold mb-4 flex items-center gap-2">
                <span class="animate-spin inline-block w-4 h-4 border-2 border-t-transparent border-purple-500 rounded-full"></span>
                Rebuilding Codebase Database
            </h3>
            <p class="text-sm text-gray-400 mb-4">Please wait while the indexer scans the project files. The chat interface is temporarily locked.</p>
            
            <div id="db-build-terminal" class="bg-black text-green-400 font-mono p-4 rounded h-72 overflow-y-auto text-xs leading-relaxed border border-gray-950">
                <div id="db-build-terminal-log">Initializing build pipeline...<br></div>
            </div>
            
            <div class="mt-4 flex justify-between items-center">
                <span id="db-build-modal-status" class="text-xs text-gray-400">Status: Running...</span>
                <button id="db-build-modal-close" disabled class="bg-gray-600 cursor-not-allowed opacity-50 text-white font-bold py-2 px-4 rounded text-sm focus:outline-none" onclick="document.getElementById('db-build-modal').remove()">
                    Building...
                </button>
            </div>

            <script>
                (function() {
                    const terminal = document.getElementById('db-build-terminal');
                    const log = document.getElementById('db-build-terminal-log');
                    const status = document.getElementById('db-build-modal-status');
                    const closeBtn = document.getElementById('db-build-modal-close');
                    
                    const evtSource = new EventSource('/project/build-db/stream');
                    
                    evtSource.onmessage = function(event) {
                        try {
                            const data = JSON.parse(event.data);
                            if (data.type === 'log') {
                                log.innerHTML += data.content + '<br>';
                                terminal.scrollTop = terminal.scrollHeight;
                            } else if (data.type === 'finish') {
                                evtSource.close();
                                status.textContent = 'Status: Complete!';
                                status.className = 'text-xs text-green-400 font-bold';
                                closeBtn.removeAttribute('disabled');
                                closeBtn.className = 'bg-green-600 hover:bg-green-700 text-white font-bold py-2 px-4 rounded text-sm cursor-pointer';
                                closeBtn.textContent = 'Done';
                                const statusEl = document.getElementById('db-build-status');
                                if (statusEl) statusEl.innerHTML = '<span class="text-green-500 font-semibold">Database ready</span>';
                            } else if (data.type === 'error') {
                                evtSource.close();
                                status.textContent = 'Status: Failed!';
                                status.className = 'text-xs text-red-400 font-bold';
                                closeBtn.removeAttribute('disabled');
                                closeBtn.className = 'bg-red-600 hover:bg-red-700 text-white font-bold py-2 px-4 rounded text-sm cursor-pointer';
                                closeBtn.textContent = 'Close';
                                const statusEl = document.getElementById('db-build-status');
                                if (statusEl) statusEl.innerHTML = '<span class="text-red-500 font-semibold">Database build failed</span>';
                            }
                        } catch (e) {
                            console.error('SSE Error:', e);
                        }
                    };
                    
                    evtSource.onerror = function(err) {
                        console.error('SSE connection error:', err);
                        evtSource.close();
                        log.innerHTML += '<span class="text-red-500">Connection error. Check backend logs.</span><br>';
                        status.textContent = 'Status: Connection Lost';
                        status.className = 'text-xs text-red-500';
                        closeBtn.removeAttribute('disabled');
                        closeBtn.className = 'bg-red-600 hover:bg-red-700 text-white font-bold py-2 px-4 rounded text-sm cursor-pointer';
                        closeBtn.textContent = 'Close';
                    };
                })();
            </script>
        </div>
    </div>
    """
    return modal_html

@app.route('/project/build-db/stream')
def build_project_db_stream():
    target_root = os.environ.get("CODEBASE_DB_PATH", os.getcwd())
    app_dir = os.path.dirname(os.path.abspath(__file__))
    
    # 1. Reset database connections first to free the file lock
    try:
        _CodebaseManager.reset_connections()
    except Exception as e:
        print(f"Warning: Failed to reset codebase manager connections before build: {e}")

    # 2. Run venv setup
    venv_script = os.path.join(app_dir, 'venv_setup.py')
    try:
        subprocess.run([sys.executable, venv_script, target_root], cwd=app_dir, check=True, text=True, encoding='utf-8', errors='replace')
    except Exception as e:
        print(f"Venv setup failed: {e}")

    script_path = os.path.join(app_dir, 'build_code_db.py')

    @stream_with_context
    def generate_build_logs():
        try:
            # Start the python DB build script as a subprocess
            process = subprocess.Popen(
                [sys.executable, script_path, target_root],
                cwd=app_dir,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                errors='replace',
                bufsize=1
            )
            
            # Read stdout line by line
            while True:
                line = process.stdout.readline()
                if not line:
                    if process.poll() is not None:
                        break
                    continue
                # Yield log line as SSE message
                clean_line = line.strip()
                if clean_line:
                    yield f"data: {json.dumps({'type': 'log', 'content': clean_line})}\n\n"
            
            return_code = process.wait()
            if return_code == 0:
                yield f"data: {json.dumps({'type': 'finish', 'content': 'success'})}\n\n"
            else:
                yield f"data: {json.dumps({'type': 'error', 'content': f'Process exited with status code {return_code}'})}\n\n"
                
        except Exception as e:
            yield f"data: {json.dumps({'type': 'error', 'content': str(e)})}\n\n"

    headers = {'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache'}
    return Response(generate_build_logs(), headers=headers)

@app.route('/')
def index():
    try:
        sorted_instances = chat_manager.get_all_instances_sorted()
        initial_instance_obj = sorted_instances[0] if sorted_instances else None
        # Auto-sync project workspace to the initial active conversation if it has a valid project_root
        if initial_instance_obj and initial_instance_obj.project_root and os.path.isdir(initial_instance_obj.project_root):
            _activate_project_root(initial_instance_obj.project_root)

        grouped = chat_manager.get_grouped_instances()
        print(f"Rendering index. Active instance IDs: {[inst.instance_id for inst in sorted_instances]}")
        return render_template(
            'index.html',
            active_instance_objects=sorted_instances,
            grouped_instances=grouped,
            initial_instance=initial_instance_obj,
            active_instance_id=initial_instance_obj.instance_id if initial_instance_obj else None,
            filter_scope='all',
            search_query=''
        )
    except Exception as e:
        import traceback
        print(f"ERROR in '/' route: {e}\n{traceback.format_exc()}")
        return "<h1>Server Error</h1><p>Could not load chat interface.</p>", 500


@app.route('/sidebar/conversations', methods=['GET'])
def get_sidebar_conversations():
    """Renders the grouped conversation list (Pinned, Open, Closed/Archived) for the sidebar."""
    scope = request.args.get('scope', 'all').strip().lower()
    search_query = request.args.get('q', '').strip()
    active_id = request.args.get('active_id', '').strip()

    current_root = os.environ.get("CODEBASE_DB_PATH", os.getcwd()).replace("\\", "/")
    project_filter = current_root if scope == 'project' else None
    grouped = chat_manager.get_grouped_instances(project_root=project_filter, search_query=search_query)

    return render_template(
        'partials/sidebar_conversations.html',
        grouped_instances=grouped,
        active_instance_id=active_id,
        filter_scope=scope,
        search_query=search_query
    )


@app.route('/project/journal', methods=['GET'])
def view_project_journal():
    """Renders the shared Project Journal & Kanban Milestone viewer for the active workspace."""
    current_root = os.environ.get("CODEBASE_DB_PATH", os.getcwd())
    journal_path = os.path.join(current_root, "project_journal.json")
    instance_id = request.args.get('instance_id', '')

    journal_data = {}
    if os.path.exists(journal_path):
        try:
            with open(journal_path, 'r', encoding='utf-8') as f:
                journal_data = json.load(f)
        except Exception as e:
            print(f"Error reading project_journal.json: {e}")

    # Group entries by base title (stripping _vX) and extract latest + versions
    grouped_entries = {}
    for title, item in journal_data.items():
        base_title = re.sub(r'_v\d+$', '', title)
        ver_match = re.search(r'_v(\d+)$', title)
        ver_num = int(ver_match.group(1)) if ver_match else 0
        if base_title not in grouped_entries:
            grouped_entries[base_title] = []
        grouped_entries[base_title].append({
            "title": title,
            "base_title": base_title,
            "version": ver_num,
            "timestamp": item.get("timestamp", ""),
            "content": item.get("content", "")
        })

    latest_entries = []
    master_plan = None
    milestones = []

    for base_title, versions in sorted(grouped_entries.items(), key=lambda x: x[0]):
        versions.sort(key=lambda v: v["version"], reverse=True)
        latest = versions[0]
        latest["all_versions"] = versions
        if base_title.lower() == "master_plan":
            master_plan = latest
            # Parse Kanban checklist items from Master_Plan content
            for line in latest["content"].splitlines():
                stripped = line.strip()
                m = re.match(r'^-\s*\[([ xX])\]\s*(.+)$', stripped)
                if m:
                    is_done = m.group(1).lower() == 'x'
                    text = m.group(2).strip()
                    status_tag = "COMPLETED" if is_done else "PENDING"
                    if "in_progress" in text.lower():
                        status_tag = "IN_PROGRESS"
                    elif "failed" in text.lower():
                        status_tag = "FAILED"
                    milestones.append({
                        "done": is_done,
                        "text": text,
                        "status": status_tag
                    })
        else:
            latest_entries.append(latest)

    completed_count = sum(1 for ms in milestones if ms["done"])
    total_milestones = len(milestones)
    progress_pct = int((completed_count / total_milestones) * 100) if total_milestones > 0 else 0

    return render_template(
        'partials/project_journal.html',
        project_name=os.path.basename(current_root.rstrip("/\\")) or current_root,
        project_root=current_root.replace("\\", "/"),
        master_plan=master_plan,
        milestones=milestones,
        completed_count=completed_count,
        total_milestones=total_milestones,
        progress_pct=progress_pct,
        entries=latest_entries,
        total_raw_entries=len(journal_data),
        instance_id=instance_id
    )


@app.route('/personas/instantiate', methods=['POST'])
def instantiate_persona_route():
    persona_name = request.form.get('persona_name')
    
    if not persona_name:
        return "<div class='text-red-500 p-4'>Error: Persona name not provided.</div>", 400

    instance, message = persona_manager.instantiate_persona(persona_name, chat_manager)

    if not instance:
        return f"<div class='text-red-500 p-4'>{message}</div>", 500

    response_html = render_template('chat_instance.html', instance=instance)
    response = Response(response_html)
    response.headers['HX-Trigger'] = json.dumps({
        "addTab": {"id": instance.instance_id, "name": instance.name},
        "refreshSidebar": {"active_id": instance.instance_id},
        "setActiveInstance": {
            "id": instance.instance_id,
            "name": instance.name,
            "project_name": instance.project_basename
        }
    })
    return response, 200


@app.route('/chat/new', methods=['POST'])
def new_chat():
    provider = request.form.get('provider', DEFAULT_PROVIDER)
    api_key = request.form.get('api_key')
    persona_name = request.form.get('persona_name', '').strip()

    print(f"Creating new chat with provider: {provider}, persona: {persona_name}")
    if persona_name:
        instance, msg = persona_manager.instantiate_persona(persona_name, chat_manager)
        if not instance:
            return f"<div class='text-red-500 p-4'>{msg}</div>", 400
    else:
        instance = chat_manager.create_instance(
            provider_name=provider,
            api_key=api_key,
            caller="User",
            project_root=os.environ.get("CODEBASE_DB_PATH", os.getcwd())
        )

    if not instance:
        error_msg = "Failed to create instance. Check provider/key settings."
        return f"<div class='text-red-500 p-4'>{error_msg}</div>", 400

    response_html = render_template('chat_instance.html', instance=instance)
    response = Response(response_html)
    response.headers['HX-Trigger'] = json.dumps({
        "addTab": {"id": instance.instance_id, "name": instance.name},
        "refreshSidebar": {"active_id": instance.instance_id},
        "setActiveInstance": {
            "id": instance.instance_id,
            "name": instance.name,
            "project_name": instance.project_basename
        }
    })
    return response, 200


@app.route('/chat/<instance_id>', methods=['GET'])
def get_chat_instance(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance:
        return "<div class='text-red-500 p-4'>Chat instance not found.</div>", 404

    # If the user clicks on an archived conversation, automatically re-open it!
    was_archived = getattr(instance, 'status', 'active') == 'archived'
    if was_archived:
        instance.status = 'active'

    # Auto-switch project workspace to match the conversation's bound project_root
    project_switched = False
    if instance.project_root and os.path.isdir(instance.project_root):
        current_root = os.environ.get("CODEBASE_DB_PATH", "").replace("\\", "/").rstrip("/")
        target_root = instance.project_root.replace("\\", "/").rstrip("/")
        if current_root.lower() != target_root.lower():
            project_switched, _ = _activate_project_root(instance.project_root)

    instance.update_last_used()
    chat_manager.save_instance_state(instance_id)

    print(f"Rendering chat instance {instance_id}. Model: '{instance.selected_model}'")
    response_html = render_template('chat_instance.html', instance=instance)
    response = Response(response_html)

    triggers = {
        "setActiveInstance": {
            "id": instance.instance_id,
            "name": instance.name,
            "project_name": instance.project_basename,
            "project_switched": project_switched
        }
    }
    if was_archived or project_switched:
        triggers["refreshSidebar"] = {"active_id": instance.instance_id}
    if project_switched:
        triggers["refreshProjectList"] = {}
        triggers["projectChanged"] = {
            "project_root": instance.project_root.replace("\\", "/"),
            "project_name": instance.project_basename
        }

    response.headers['HX-Trigger'] = json.dumps(triggers)
    return response


@app.route('/chat/<instance_id>/close', methods=['DELETE', 'POST'])
@app.route('/chat/<instance_id>/archive', methods=['POST', 'DELETE'])
def close_chat_instance(instance_id):
    """
    Non-destructively closes (archives) a conversation so it moves to 'Closed / Archived History'
    and can be re-opened at any time.
    """
    archived = chat_manager.archive_instance(instance_id)
    if not archived:
        return "Instance not found", 404

    remaining_active = chat_manager.get_all_instances_sorted(include_archived=False)
    next_id = remaining_active[0].instance_id if remaining_active else None

    resp = Response("", status=200)
    resp.headers['HX-Trigger'] = json.dumps({
        "refreshSidebar": {"active_id": next_id},
        "conversationArchived": {
            "archived_id": instance_id,
            "next_id": next_id
        }
    })
    return resp


@app.route('/chat/<instance_id>/restore', methods=['POST'])
def restore_chat_instance(instance_id):
    """Re-opens a closed/archived conversation and loads it into the main viewport."""
    instance = chat_manager.restore_instance(instance_id)
    if not instance:
        return "<div class='text-red-500 p-4'>Archived conversation not found.</div>", 404

    project_switched = False
    if instance.project_root and os.path.isdir(instance.project_root):
        current_root = os.environ.get("CODEBASE_DB_PATH", "").replace("\\", "/").rstrip("/")
        target_root = instance.project_root.replace("\\", "/").rstrip("/")
        if current_root.lower() != target_root.lower():
            project_switched, _ = _activate_project_root(instance.project_root)

    response_html = render_template('chat_instance.html', instance=instance)
    resp = Response(response_html, status=200)
    triggers = {
        "refreshSidebar": {"active_id": instance.instance_id},
        "setActiveInstance": {
            "id": instance.instance_id,
            "name": instance.name,
            "project_name": instance.project_basename,
            "project_switched": project_switched
        }
    }
    if project_switched:
        triggers["refreshProjectList"] = {}
        triggers["projectChanged"] = {
            "project_root": instance.project_root.replace("\\", "/"),
            "project_name": instance.project_basename
        }
    resp.headers['HX-Trigger'] = json.dumps(triggers)
    return resp


@app.route('/chat/<instance_id>/pin', methods=['POST'])
def toggle_pin_chat_instance(instance_id):
    """Toggles a conversation between pinned and active."""
    new_status = chat_manager.toggle_pin_instance(instance_id)
    if not new_status:
        return "Instance not found", 404
    resp = Response("", status=200)
    resp.headers['HX-Trigger'] = json.dumps({
        "refreshSidebar": {"active_id": instance_id}
    })
    return resp


@app.route('/chat/<instance_id>/assign-project', methods=['POST'])
def assign_chat_to_current_project(instance_id):
    """Binds the conversation to the currently selected project root."""
    instance = chat_manager.get_instance(instance_id)
    if not instance:
        return "Instance not found", 404
    current_root = os.environ.get("CODEBASE_DB_PATH", os.getcwd()).replace("\\", "/")
    instance.project_root = current_root
    chat_manager.save_instance_state(instance_id)
    resp = Response(render_template('partials/status_update.html', instance_id=instance_id, message=f"Linked to project '{instance.project_basename}'."))
    resp.headers['HX-Trigger'] = json.dumps({
        "refreshSidebar": {"active_id": instance_id}
    })
    return resp


@app.route('/chat/<instance_id>/delete', methods=['DELETE', 'POST'])
def delete_chat_permanently(instance_id):
    """Permanently deletes a conversation from memory and SQLite."""
    removed = chat_manager.remove_instance(instance_id, delete_file=True)
    if not removed:
        return "Instance not found", 404

    remaining_active = chat_manager.get_all_instances_sorted(include_archived=False)
    next_id = remaining_active[0].instance_id if remaining_active else None

    resp = Response("", status=200)
    resp.headers['HX-Trigger'] = json.dumps({
        "refreshSidebar": {"active_id": next_id},
        "conversationArchived": {
            "archived_id": instance_id,
            "next_id": next_id
        }
    })
    return resp


@app.route('/chat/<instance_id>/rename', methods=['POST'])
def rename_chat(instance_id):
    data = request.get_json(silent=True) or request.form
    new_name = (data.get('new_name') or '').strip()
    if not new_name:
        return jsonify({"status": "error", "message": "New name not provided."}), 400
    instance = chat_manager.get_instance(instance_id)
    if not instance:
        return jsonify({"status": "error", "message": "Chat instance not found."}), 404
    instance.name = new_name
    chat_manager.save_instance_state(instance_id)
    return jsonify({"status": "success", "new_name": new_name, "instance_id": instance_id})

@app.route('/chat/<instance_id>/config', methods=['POST'])
def update_config(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance: return "Not Found", 404
    if instance.is_generating: return Response(status=409, response="Cannot change config while generating.")
    instance.update_last_used()
    data = request.form
    try:
        instance.set_config(
            model=data.get('model'),
            system_prompt=data.get('system_prompt'),
            temp=data.get('temperature'),
            top_p=data.get('top_p'),
            max_turns=data.get('max_turns'),
            thinking=data.get('thinking') == 'on', # Checkbox value is 'on' if checked
            thinking_level=data.get('thinking_level'),
            thinking_budget=data.get('thinking_budget')
        )
        chat_manager.save_instance_state(instance_id)
        resp = Response(render_template('partials/status_update.html', instance_id=instance_id, message="Config updated."))
        resp.headers['HX-Trigger'] = json.dumps({"refreshSidebar": {"active_id": instance_id}})
        return resp
    except Exception as e:
        return render_template('partials/status_update.html', instance_id=instance_id, message=f"Error: {e}", is_error=True)

@app.route('/chat/<instance_id>/apply_persona', methods=['POST'])
def apply_persona(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance: return "Not Found", 404
    if instance.is_generating: return Response(status=409, response="Cannot change persona while generating.")
    
    persona_name = request.form.get('persona_name')
    if not persona_name:
        return render_template('partials/status_update.html', instance_id=instance_id, message="No persona selected.", is_error=True)

    try:
        # 1. Get Persona Details
        from my_tools import persona_manager
        details_json = persona_manager.get_persona_details(persona_name)
        details = json.loads(details_json)
        
        if details.get("status") == "error":
            return render_template('partials/status_update.html', instance_id=instance_id, message=f"Persona '{persona_name}' not found.", is_error=True)

        # 2. Update Instance Config (Keep current model and provider)
        model_config = details.get("model_config", {})
        instance.set_config(
            system_prompt=details.get("system_prompt"),
            # We specifically DO NOT override instance.selected_model here
            # to respect the user's UI selection.
            temp=model_config.get("generation_params", {}).get("temperature"),
            thinking=model_config.get("generation_params", {}).get("thinking")
        )

        # 3. Clear and Register Tools
        # We unregister all current tools first for a clean swap
        for tool_name in list(instance.tool_manager.active_tools.keys()):
            instance.unregister_tool(tool_name)
            
        instance.tool_manager.build_module_map()
        for tool_name in details.get("tools", []):
            module_path = instance.tool_manager.tool_module_map.get(tool_name)
            if module_path:
                instance.register_tool(name=tool_name, module_path=module_path, function_name=tool_name)

        instance.persona_name = persona_name
        instance.name = f"{persona_name} Mode"
        chat_manager.save_instance_state(instance_id)
        
        # Return the whole instance block to refresh the UI with new prompt/tools
        resp = Response(render_template('chat_instance.html', instance=instance))
        resp.headers['HX-Trigger'] = json.dumps({
            "refreshSidebar": {"active_id": instance_id}
        })
        return resp
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        return render_template('partials/status_update.html', instance_id=instance_id, message=f"Apply Error: {e}", is_error=True)

@app.route('/chat/<instance_id>/send', methods=['POST'])
def send_user_message(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance: return "Not Found", 404
    if instance.is_generating: return Response(status=409, response="Already generating.")
    instance.update_last_used()
    user_content = request.form.get('user_input', '').strip()
    saved_files_metadata = []
    instance_files_to_process = []

    uploaded_files = request.files.getlist('files')
    for file_storage in uploaded_files:
        if not file_storage or file_storage.filename == '': continue
        safe_filename = "".join(c for c in file_storage.filename if c.isalnum() or c in (' ', '.', '_', '-')).strip()
        if not safe_filename: safe_filename = "uploaded_file"
        filename = f"upload_{int(time.time()*1000)}_{safe_filename}"
        save_path = os.path.join('chat_sessions', filename)
        try:
            os.makedirs(os.path.dirname(save_path), exist_ok=True)
            file_storage.save(save_path)
            file_meta = {'path': save_path, 'mimetype': file_storage.mimetype or 'application/octet-stream', 'filename': safe_filename}
            saved_files_metadata.append(file_meta)
            instance_files_to_process.append(file_meta)
        except Exception as e:
            print(f"Error saving file {file_storage.filename}: {e}")

    if not user_content and not instance_files_to_process:
        return Response(status=204)

    instance._latest_user_content = user_content
    instance._latest_uploaded_files = instance_files_to_process

    user_msg = {"role": "user", "content": user_content, "timestamp": datetime.datetime.now().isoformat(), "files": saved_files_metadata}
    instance.chat_history.append(user_msg)
    chat_manager.save_instance_state(instance_id)

    user_html = render_template('partials/message_turn.html', msg=user_msg)
    stream_id = f"stream-{instance_id}-{int(time.time()*1000)}"
    stream_placeholder_html = f'<div id="{stream_id}" class="assistant-streaming-placeholder"></div>'

    response_html = user_html + stream_placeholder_html
    response = Response(response_html)
    response.headers['HX-Trigger'] = json.dumps({
        f"startSSE-{instance_id}": {"target_id": stream_id},
        "refreshSidebar": {"active_id": instance_id}
    })
    return response

@app.route('/chat/<instance_id>/stream')
def stream_response(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance:
        return Response("data: "+json.dumps({"type":"error", "content":"Chat instance not found."})+"\n\n", status=404, mimetype='text/event-stream')

    sse_message_queue = queue.Queue()
    instance.start_streaming_generation(sse_message_queue)

    @stream_with_context
    def generate_sse():
        try:
            while True:
                try:
                    # Shorter timeout to allow sending heartbeats
                    message_json = sse_message_queue.get(timeout=15)
                    if message_json is None:
                        break
                    yield f"data: {message_json}\n\n"
                    sse_message_queue.task_done()
                except queue.Empty:
                    # Send an SSE heartbeat (comment) to keep the connection alive
                    yield ": heartbeat\n\n"
        except Exception as e:
             yield f"data: {json.dumps({'type': 'error', 'content': f'SSE generator error: {e}'})}\n\n"
        finally:
             pass
    headers = {'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache'}
    return Response(generate_sse(), headers=headers)

@app.route('/chat/<instance_id>/stop', methods=['POST'])
def stop_generation(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance: return "Not Found", 404
    instance.stop_generation()
    return render_template('partials/status_update.html', message="Stop requested.", instance_id=instance_id)

@app.route('/chat/<instance_id>/clear', methods=['POST'])
def clear_chat(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance: return "Not Found", 404
    instance.clear_history()
    chat_manager.save_instance_state(instance_id)
    return render_template('chat_instance.html', instance=instance)

@app.route('/chat/<instance_id>/edit', methods=['GET'])
def get_edit_context_form(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance: return "Not Found", 404
    if instance.is_generating: return "Cannot edit while generating", 409
    return render_template('partials/context_editor.html', instance=instance)

@app.route('/chat/<instance_id>/edit', methods=['POST'])
def save_edited_context(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance: return "Not Found", 404
    if instance.is_generating: return "Cannot edit while generating", 409

    original_history = [msg.copy() for msg in instance.chat_history]
    edited_history = []
    form_keys = list(request.form.keys())
    indices = set()
    for key in form_keys:
        if key.startswith('msg_') and key.endswith('_role'):
            idx_str = key[len('msg_'):-len('_role')]
            if idx_str.startswith('new_'):
                try: idx_val = float(idx_str[len('new_'):]) + 0.5
                except ValueError: continue
            else:
                try: idx_val = int(idx_str)
                except ValueError: continue
            indices.add((idx_val, idx_str))
    sorted_indices = sorted(indices, key=lambda item: item[0])

    for _, idx_str in sorted_indices:
        prefix = f"msg_{idx_str}_"
        role = request.form.get(prefix + 'role', '').strip().lower()
        content = request.form.get(prefix + 'content', '')
        timestamp = request.form.get(prefix + 'timestamp', '')
        if role not in ['user', 'assistant', 'system', 'tool']:
            print(f"Warning: Unexpected role '{role}' found in edit context. Preserving as is.")
        if content.strip() == '' and idx_str.startswith('new_'): continue

        orig_msg = None
        if not idx_str.startswith('new_'):
            try:
                orig_idx = int(idx_str)
                if 0 <= orig_idx < len(original_history):
                    orig_msg = original_history[orig_idx]
            except ValueError:
                pass

        msg_data = {"role": role, "content": content, "timestamp": timestamp}
        if orig_msg:
            if orig_msg.get("id"):
                msg_data["id"] = orig_msg["id"]
            if orig_msg.get("files"):
                msg_data["files"] = orig_msg["files"]
            if orig_msg.get("thought_signature"):
                msg_data["thought_signature"] = orig_msg["thought_signature"]
            if orig_msg.get("name"):
                msg_data["name"] = orig_msg["name"]

        # --- Handle Thoughts ---
        thoughts = request.form.get(prefix + 'thoughts')
        if thoughts:
             msg_data["thoughts"] = thoughts

        # --- Handle Tool Calls (full JSON array or single fallback) ---
        tool_calls_json = request.form.get(prefix + 'tool_calls_json')
        tool_call_id = request.form.get(prefix + 'tool_call_id')
        if role == 'assistant' and tool_calls_json:
            try:
                parsed_calls = json.loads(tool_calls_json)
                if isinstance(parsed_calls, list) and parsed_calls:
                    msg_data["tool_calls"] = parsed_calls
            except Exception:
                if orig_msg and orig_msg.get("tool_calls"):
                    msg_data["tool_calls"] = orig_msg["tool_calls"]
        elif tool_call_id:
            if role == 'assistant':
                tool_name = request.form.get(prefix + 'tool_name')
                tool_arguments = request.form.get(prefix + 'tool_arguments')
                try:
                    tool_args_parsed = json.loads(tool_arguments)
                except (json.JSONDecodeError, TypeError):
                    tool_args_parsed = tool_arguments

                # Preserve additional tool calls if original message had multiple
                extra_calls = []
                if orig_msg and isinstance(orig_msg.get("tool_calls"), list) and len(orig_msg["tool_calls"]) > 1:
                    extra_calls = orig_msg["tool_calls"][1:]

                first_call = {"id": tool_call_id, "name": tool_name, "arguments": tool_args_parsed, "type": "function"}
                if orig_msg and isinstance(orig_msg.get("tool_calls"), list) and orig_msg["tool_calls"]:
                    if orig_msg["tool_calls"][0].get("thought_signature"):
                        first_call["thought_signature"] = orig_msg["tool_calls"][0]["thought_signature"]

                msg_data["tool_calls"] = [first_call] + extra_calls
            elif role == 'tool':
                msg_data["tool_call_id"] = tool_call_id
        edited_history.append(msg_data)

    instance.chat_history = edited_history
    chat_manager.save_instance_state(instance_id)
    return render_template('chat_instance.html', instance=instance)

@app.route('/chat/<instance_id>/auto-rename', methods=['POST'])
def auto_rename_chat(instance_id):
    """Summarizes the chat so far and renames the instance automatically."""
    instance = chat_manager.get_instance(instance_id)
    if not instance or len(instance.chat_history) < 1:
        return jsonify({"status": "skipped"})
    
    # Only auto-rename if it still has the default "Chat-XXXX" name
    if not instance.name.startswith("Chat-"):
        return jsonify({"status": "skipped", "reason": "already renamed"})

    try:
        # Construct a simple prompt for summarization
        first_msg = instance.chat_history[0].get('content', '')[:500]
        prompt = f"Summarize this chat topic in 2-3 words for a short tab title. Only return the title, no quotes or period.\n\nTopic: {first_msg}"
        
        if not instance.api_client:
             return jsonify({"status": "error", "message": "No API client connected"})
             
        stop_evt = threading.Event()
        gen = instance.api_client.send_message_stream_yield(
            messages=[{"role": "user", "content": prompt}],
            config={"model": instance.selected_model, "temperature": 0.3},
            stop_event=stop_evt
        )
        
        summary = ""
        for msg_type, content in gen:
            if msg_type in ('chunk', 'finish'):
                summary += content
            if msg_type == 'error':
                return jsonify({"status": "error", "message": content})

        new_name = summary.strip().strip('"').strip("'").strip('.')
        if new_name:
            instance.name = new_name[:48]
            chat_manager.save_instance_state(instance_id)
            return jsonify({"status": "success", "new_name": instance.name, "instance_id": instance_id})
        
        return jsonify({"status": "error", "message": "Empty summary"})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})

@app.route('/chat/<instance_id>/save_persona', methods=['POST'])
def save_persona(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance: return "Not Found", 404
    
    data = request.form
    persona_name = data.get('new_persona_name')
    competency = data.get('new_persona_competency') or "Custom created persona."
    
    if not persona_name:
        return render_template('partials/status_update.html', instance_id=instance_id, message="Persona name is required.", is_error=True)

    try:
        # 1. Prepare Persona Data
        system_prompt = data.get('system_prompt') or instance.system_prompt
        model = data.get('model') or instance.selected_model
        # Get provider from instance
        provider = instance.api_client_class_name.replace('Client', '') if instance.api_client_class_name else DEFAULT_PROVIDER
        
        # Get params, ensuring types are correct
        try:
            temp = float(data.get('temperature', 0.7))
            top_p = float(data.get('top_p', 0.95))
            thinking = data.get('thinking', 'off') == 'on'
        except (ValueError, TypeError):
            temp, top_p, thinking = 0.7, 0.95, True

        # Get currently registered tools
        tools = list(instance.tool_manager.active_tools.keys())

        persona_dict = {
            "persona_name": persona_name,
            "model_config": {
                "provider": provider,
                "model_name": model,
                "generation_params": {
                    "temperature": temp,
                    "top_p": top_p,
                    "thinking": thinking
                }
            },
            "system_prompt": system_prompt,
            "tools": tools
        }

        # 2. Save Persona File using persona_manager
        from my_tools import persona_manager
        result_json = persona_manager.create_persona(persona_name, json.dumps(persona_dict), overwrite=True)
        result = json.loads(result_json)
        
        if result.get('status') == 'error':
            return render_template('partials/status_update.html', instance_id=instance_id, message=f"Save Error: {result.get('message')}", is_error=True)

        # 3. Update role_registry.json
        app_root = os.path.dirname(os.path.abspath(__file__))
        registry_path = os.path.join(app_root, 'personas', 'role_registry.json')
        
        if os.path.exists(registry_path):
            with open(registry_path, 'r', encoding='utf-8') as f:
                registry = json.load(f)
            
            # Check if already exists, if so update competency
            roles = registry.get("roles", [])
            found = False
            for role in roles:
                if role['name'] == persona_name:
                    role['competency'] = competency
                    role['tools'] = tools
                    found = True
                    break
            
            if not found:
                roles.append({
                    "name": persona_name,
                    "file": f"{persona_name}.json",
                    "competency": competency,
                    "tools": tools
                })
            
            registry['roles'] = roles
            with open(registry_path, 'w', encoding='utf-8') as f:
                json.dump(registry, f, indent=2)

        return render_template('partials/status_update.html', instance_id=instance_id, message=f"Persona '{persona_name}' saved and registered.")

    except Exception as e:
        import traceback
        traceback.print_exc()
        return render_template('partials/status_update.html', instance_id=instance_id, message=f"Unexpected Error: {e}", is_error=True)

@app.route('/chat/<instance_id>/save', methods=['POST'])
def save_chat_state(instance_id):
    filename = chat_manager.save_instance_state(instance_id)
    if filename:
        return render_template('partials/status_update.html', message="Session saved.", instance_id=instance_id)
    else:
        return render_template('partials/status_update.html', message="Error saving session.", instance_id=instance_id, is_error=True)

@app.route('/chat/<instance_id>/last_message', methods=['GET'])
def get_last_message(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance or not instance.chat_history:
        return "", 204
    last_msg = instance.chat_history[-1]
    rendered = render_template('partials/message_turn.html', msg=last_msg)
    response = Response(rendered)
    return response

@app.route('/chat/<instance_id>/connect', methods=['POST'])
def connect_instance(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance: return "Not Found", 404
    provider_name = request.form.get('provider')
    model_name = request.form.get('model')
    try:
        from chat_manager import API_CLIENT_CLASSES
        client_class = API_CLIENT_CLASSES.get(provider_name)
        target_class_name = client_class.__name__ if client_class else None
        
        # If changing provider, clear the previous model so it defaults to the new provider's model
        if current_class := instance.api_client_class_name:
            if current_class != target_class_name:
                instance.selected_model = ""
                
        instance.connect_api_client(provider_name)
        
        # Only set custom model if it is in the new provider's available list
        if model_name and model_name in instance.available_models_list:
            instance.selected_model = model_name
            
        chat_manager.save_instance_state(instance_id)
        instance.connection_error = None
    except Exception as e:
        instance.connection_error = str(e)
    return render_template('chat_instance.html', instance=instance)

@app.route('/chat/<instance_id>/tools', methods=['GET'])
def get_tools_form(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance: return "Not Found", 404
    return render_template('partials/tools_manager.html', instance=instance)

# Update these routes in app.py

@app.route('/chat/<instance_id>/tools/discover', methods=['GET'])
def discover_tools_route(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance: return "Not Found", 404
    # Use generic listdir or tool_manager logic
    modules = instance.tool_manager.tool_module_map.values()
    # De-duplicate
    modules = list(set(modules))
    return render_template('partials/_tool_discovery_step1.html', instance=instance, modules=modules)

@app.route('/chat/<instance_id>/tools/scan-module', methods=['GET'])
def scan_module_route(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance: return "Not Found", 404
    module_path = request.args.get('module_path')
    # Use ToolManager
    unregistered_tools = instance.tool_manager.scan_module_for_tools(module_path)
    return render_template('partials/_tool_discovery_step2.html', instance=instance, module_path=module_path, tools=unregistered_tools)

@app.route('/chat/<instance_id>/tools/register-batch', methods=['POST'])
def register_batch_route(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance: return "Not Found", 404
    module_path = request.form.get('module_path')
    function_names = request.form.getlist('function_names')
    
    success_count = 0
    for func_name in function_names:
        # Calls ChatInstance.register_tool which handles the Sync
        if instance.register_tool(func_name, module_path, func_name):
            success_count += 1
            
    chat_manager.save_instance_state(instance_id)
    return render_template('partials/tools_manager.html', instance=instance, status_message=f"Registered {success_count} tools.")

@app.route('/chat/<instance_id>/tools/<tool_name>', methods=['DELETE'])
def unregister_tool_route(instance_id, tool_name):
    instance = chat_manager.get_instance(instance_id)
    if not instance: return "Not Found", 404
    
    # Calls ChatInstance.unregister_tool which handles the Sync
    instance.unregister_tool(tool_name)
    
    chat_manager.save_instance_state(instance_id)
    return render_template('partials/tools_manager.html', instance=instance, status_message=f"Tool {tool_name} removed.")

@app.route('/chat/<instance_id>/tools/register-manual', methods=['POST'])
def register_tool_route_manual(instance_id):
    instance = chat_manager.get_instance(instance_id)
    if not instance: return "Not Found", 404
    if instance.is_generating: return Response(status=409, response="Cannot change tools while generating.")
    tool_name = request.form.get('tool_name', '').strip()
    module_path = request.form.get('module_path', '').strip()
    function_name = request.form.get('function_name', '').strip()
    status_message = ""
    is_error = False
    if not tool_name or not module_path or not function_name:
        status_message = "Error: Tool name, module path, and function name are required."
        is_error = True
    else:
        try:
            spec = importlib.util.find_spec(module_path)
            if spec is None:
                 raise ModuleNotFoundError()
        except ModuleNotFoundError:
             status_message = f"Error: Module '{module_path}' not found or invalid."
             is_error = True
        except Exception as e:
             status_message = f"Error checking module '{module_path}': {e}"
             is_error = True
        if not is_error:
            success = instance.register_tool(name=tool_name, module_path=module_path, function_name=function_name)
            if success:
                chat_manager.save_instance_state(instance_id)
                status_message = f"Tool '{tool_name}' registered manually."
            else:
                status_message = instance.connection_error or f"Failed to register tool '{tool_name}'. Check logs."
                instance.connection_error = None
                is_error = True
    return render_template('partials/tools_manager.html', instance=instance, status_message=status_message, is_error=is_error)

# --- Event Monitor Controls ---

@app.route('/api/models/<provider>')
def get_provider_models(provider):
    """Returns available models for a given provider."""
    try:
        client_class = API_CLIENT_CLASSES.get(provider)
        if not client_class:
             return jsonify({"error": "Provider not found", "models": []}), 404
        
        # 1. Resolve API Key
        env_var_name = f"{provider.upper().replace('CLIENT','').replace('.','_')}_API_KEY"
        api_key = os.getenv(env_var_name)
        
        # 2. Instantiate (Handle missing key gracefully for local providers like Ollama)
        try:
            # Some clients might require api_key in init, others (Ollama) might not strictly need it
            # We pass it if we have it, or a dummy if strictly required by signature but not used (logic depends on client)
            if api_key:
                client = client_class(api_key=api_key)
            else:
                # Try instantiating without arguments if possible, or with dummy
                try:
                    client = client_class() 
                except TypeError:
                    client = client_class(api_key="dummy_key_for_listing")
        except Exception as e:
             print(f"Error instantiating {provider}: {e}")
             return jsonify({"status": "error", "message": f"Init failed: {e}", "models": []}), 500

        # 3. Fetch Models
        try:
            # Prefer the explicit method call defined in subclasses
            if hasattr(client, 'get_available_models'):
                models = client.get_available_models()
            elif hasattr(client, 'available_models'):
                models = client.available_models
            else:
                models = ["default-model"] # Fallback
            
            return jsonify({"status": "success", "models": models})
        except Exception as e:
             print(f"Error fetching models for {provider}: {e}")
             return jsonify({"status": "error", "message": str(e), "models": []}), 500

    except Exception as e:
        return jsonify({"status": "error", "message": str(e), "models": []}), 500

@app.route('/api/monitor/logs')
def stream_monitor_logs():
    """Streams the monitor_logs.txt file via SSE."""
    log_file = "monitor_logs.txt"
    app_dir = os.path.dirname(os.path.abspath(__file__))
    log_path = os.path.join(app_dir, log_file)

    def generate():
        # Wait for file to exist
        retries = 0
        while not os.path.exists(log_path) and retries < 10:
            time.sleep(0.5)
            retries += 1
            
        if not os.path.exists(log_path):
             yield f"data: {json.dumps({'content': 'Log file not found.'})}\n\n"
             return

        with open(log_path, 'r') as f:
            # Go to end of file initially to show only new logs? 
            # Or show last N lines? Let's show last 20 lines then stream.
            lines = f.readlines()
            for line in lines[-20:]:
                yield f"data: {json.dumps({'content': line.strip()})}\n\n"
            
            f.seek(0, 2) # Go to end
            
            while True:
                line = f.readline()
                if not line:
                    time.sleep(0.5)
                    continue
                yield f"data: {json.dumps({'content': line.strip()})}\n\n"

    headers = {'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache'}
    return Response(generate(), headers=headers)


@app.route('/chat_sessions/<path:filename>')
def serve_uploaded_file(filename):
    upload_folder = 'chat_sessions'
    file_path = os.path.abspath(os.path.join(upload_folder, filename))
    upload_dir_abs = os.path.abspath(upload_folder)
    if not file_path.startswith(upload_dir_abs):
        return "Forbidden", 403
    if not os.path.exists(file_path):
        return "Not Found", 404
    return send_from_directory(upload_folder, filename)

# --- Telemetry Dashboard ---

@app.route('/telemetry/poll')
def telemetry_poll():
    """Returns telemetry snapshot with monotonic since_id, live agent states, and active instances."""
    since_id = request.args.get('since_id', default=0, type=int)
    snapshot = chat_manager.get_telemetry_snapshot(since_id=since_id)
    return jsonify({
        "status": "success",
        **snapshot
    })

@app.route('/telemetry/view')
def telemetry_view():
    """Renders the telemetry dashboard partial."""
    return render_template('partials/telemetry.html')

if __name__ == '__main__':
    os.makedirs("chat_sessions", exist_ok=True)
    os.makedirs("chat_logs", exist_ok=True)
    os.makedirs("my_tools", exist_ok=True)
    os.makedirs("personas", exist_ok=True) # --- Persona Integration: Ensure personas dir exists ---
    if not os.path.exists("my_tools/__init__.py"):
        with open("my_tools/__init__.py", "w") as f:
            pass
    app.run(debug=True, threaded=True, port=5000)

