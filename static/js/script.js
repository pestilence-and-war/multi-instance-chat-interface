// static/js/script.js

window.currentSidebarScope = 'all';

/**
 * Initializes or re-initializes OverlayScrollbars on a given element.
 * @param {HTMLElement} element The element to apply the scrollbar to.
 */
function initOverlayScrollbars(element) {
    if (!element || typeof OverlayScrollbars === 'undefined') {
        return; // Exit if library or element is not available
    }

    const isDarkMode = document.documentElement.classList.contains('dark');
    const scrollbarTheme = isDarkMode ? 'os-theme-light' : 'os-theme-dark';

    const existingInstance = OverlayScrollbars.instances().find(inst => inst.target() === element);
    if (existingInstance) {
        existingInstance.destroy();
    }

    OverlayScrollbars(element, {
        scrollbars: {
            theme: scrollbarTheme,
            autoHide: 'scroll',
            autoHideDelay: 500,
        }
    });
}

/**
 * Adds a "Copy" button to code blocks that don't have one.
 * This is safe to run multiple times.
 */
function addCopyButtons() {
    document.querySelectorAll('pre code').forEach((codeBlock) => {
        const pre = codeBlock.parentElement;
        if (pre && pre.parentElement && pre.parentElement.classList.contains('code-container')) {
            return; // Skip if the button is already there
        }

        const container = document.createElement('div');
        container.className = 'code-container';
        pre.replaceWith(container);
        container.appendChild(pre);

        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = 'Copy';
        button.className = 'copy-btn'; 

        button.addEventListener('click', () => {
            if (!navigator.clipboard) {
                button.textContent = 'N/A';
                return;
            }

            if (button.dataset.timerId) {
                clearTimeout(parseInt(button.dataset.timerId));
                button.dataset.timerId = '';
            }

            navigator.clipboard.writeText(codeBlock.innerText).then(() => {
                button.textContent = 'Copied!';
                const timerId = setTimeout(() => {
                    button.textContent = 'Copy';
                    button.dataset.timerId = '';
                }, 1500);
                button.dataset.timerId = timerId.toString();
            }).catch((err) => {
                console.error('Copy failed:', err);
                button.textContent = 'Error';
                const timerId = setTimeout(() => {
                    button.textContent = 'Copy';
                    button.dataset.timerId = '';
                }, 1500);
                button.dataset.timerId = timerId.toString();
            });
        });
        container.appendChild(button);
    });
}
window.addCopyButtons = addCopyButtons;

/**
 * Refreshes the sidebar conversations list via HTMX while preserving filter scope and search query.
 * @param {string|null} activeIdOverride 
 */
function refreshSidebarConversations(activeIdOverride) {
    const tabBar = document.getElementById('tab-bar');
    if (!tabBar || typeof htmx === 'undefined') return;

    const searchInput = document.getElementById('sidebar-search-input');
    const q = searchInput ? encodeURIComponent(searchInput.value.trim()) : '';
    const scope = encodeURIComponent(window.currentSidebarScope || 'all');
    const activeId = encodeURIComponent(activeIdOverride || window.activeInstanceId || '');

    const url = `/sidebar/conversations?scope=${scope}&q=${q}&active_id=${activeId}`;
    htmx.ajax('GET', url, { target: '#tab-bar', swap: 'innerHTML' });
}
window.refreshSidebarConversations = refreshSidebarConversations;

/**
 * Switches the sidebar filter scope between 'all' and 'project'.
 * @param {string} scope 
 */
function setSidebarFilterScope(scope) {
    window.currentSidebarScope = scope;
    const btnAll = document.getElementById('scope-btn-all');
    const btnProject = document.getElementById('scope-btn-project');

    if (btnAll && btnProject) {
        if (scope === 'project') {
            btnProject.className = "flex-1 py-1 px-2 rounded text-[11px] font-medium transition-all bg-white dark:bg-gray-700 text-indigo-600 dark:text-indigo-300 shadow-xs";
            btnAll.className = "flex-1 py-1 px-2 rounded text-[11px] font-medium transition-all text-gray-600 dark:text-gray-400 hover:text-gray-900 dark:hover:text-gray-200";
        } else {
            btnAll.className = "flex-1 py-1 px-2 rounded text-[11px] font-medium transition-all bg-white dark:bg-gray-700 text-indigo-600 dark:text-indigo-300 shadow-xs";
            btnProject.className = "flex-1 py-1 px-2 rounded text-[11px] font-medium transition-all text-gray-600 dark:text-gray-400 hover:text-gray-900 dark:hover:text-gray-200";
        }
    }
    refreshSidebarConversations();
}
window.setSidebarFilterScope = setSidebarFilterScope;

/**
 * Toggles the collapsible left workspace sidebar.
 */
function toggleWorkspaceSidebar() {
    const sidebar = document.getElementById('workspace-sidebar');
    if (!sidebar) return;
    sidebar.classList.toggle('hidden');
}
window.toggleWorkspaceSidebar = toggleWorkspaceSidebar;

/**
 * Toggles a drawer element (such as the instance Config & Persona drawer) by ID.
 * @param {string} drawerId 
 */
function toggleInstanceDrawer(drawerId) {
    const drawer = document.getElementById(drawerId);
    if (!drawer) return;
    drawer.classList.toggle('hidden');
}
window.toggleInstanceDrawer = toggleInstanceDrawer;

/**
 * Toggles the active tools badge drawer in the chat instance header.
 * @param {string} instanceId 
 */
function toggleToolsDrawer(instanceId) {
    const drawer = document.getElementById(`tools-drawer-${instanceId}`);
    if (drawer) {
        drawer.classList.toggle('hidden');
    }
}
window.toggleToolsDrawer = toggleToolsDrawer;

/**
 * File attachment preview helper for chat instances.
 * @param {Event} event 
 * @param {string} instanceId 
 */
function previewFiles(event, instanceId) {
    const input = event.target;
    const previewContainer = document.getElementById(`file-preview-${instanceId}`);
    if (!previewContainer) return;

    previewContainer.innerHTML = '';
    if (input.files && input.files.length > 0) {
        previewContainer.classList.remove('hidden');
        Array.from(input.files).forEach((file) => {
            const badge = document.createElement('div');
            badge.className = 'flex items-center gap-1 bg-indigo-50 dark:bg-indigo-900/40 text-indigo-700 dark:text-indigo-300 border border-indigo-200 dark:border-indigo-700/60 px-2 py-1 rounded text-xs font-mono';
            badge.innerHTML = `<span>📄 ${file.name}</span> <span class="text-[10px] opacity-70">(${(file.size / 1024).toFixed(1)} KB)</span>`;
            previewContainer.appendChild(badge);
        });
    } else {
        previewContainer.classList.add('hidden');
    }
}
window.previewFiles = previewFiles;

/**
 * Sends a rename request to the backend and updates both sidebar and instance header titles.
 * @param {string} instanceId 
 * @param {string} newName 
 * @param {string} originalName 
 */
function commitInstanceRename(instanceId, newName, originalName) {
    const trimmed = (newName || '').trim();
    if (!trimmed || trimmed === originalName) return;

    const tabNameSpan = document.querySelector(`#tab-button-${instanceId} .tab-name`);
    const headerTitleSpan = document.getElementById(`instance-header-title-${instanceId}`);

    if (tabNameSpan) tabNameSpan.textContent = trimmed;
    if (headerTitleSpan) headerTitleSpan.textContent = trimmed;

    fetch(`/chat/${instanceId}/rename`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ new_name: trimmed }),
    })
    .then(res => res.json())
    .then(data => {
        if (data.status !== 'success') {
            if (tabNameSpan) tabNameSpan.textContent = originalName;
            if (headerTitleSpan) headerTitleSpan.textContent = originalName;
            alert(`Error renaming conversation: ${data.message}`);
        }
    })
    .catch(err => {
        if (tabNameSpan) tabNameSpan.textContent = originalName;
        if (headerTitleSpan) headerTitleSpan.textContent = originalName;
        console.error('Rename failed:', err);
    });
}

/**
 * Starts inline rename on a sidebar conversation row.
 * @param {string} instanceId 
 * @param {Event} event 
 */
function startInlineRename(instanceId, event) {
    if (event) {
        event.stopPropagation();
        event.preventDefault();
    }
    const tabNameSpan = document.querySelector(`#tab-button-${instanceId} .tab-name`);
    if (!tabNameSpan) return;

    const originalName = tabNameSpan.textContent.trim();
    const input = document.createElement('input');
    input.type = 'text';
    input.value = originalName;
    input.className = 'tab-name-input w-full px-1.5 py-0.5 border rounded text-xs bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 border-indigo-400 focus:outline-none focus:ring-1 focus:ring-indigo-500';

    tabNameSpan.style.display = 'none';
    tabNameSpan.parentNode.insertBefore(input, tabNameSpan.nextSibling);
    input.focus();
    input.select();

    let finished = false;
    const finish = (save) => {
        if (finished) return;
        finished = true;
        const val = input.value;
        if (input.parentNode) input.parentNode.removeChild(input);
        tabNameSpan.style.display = '';
        if (save) {
            commitInstanceRename(instanceId, val, originalName);
        }
    };

    input.addEventListener('blur', () => finish(true));
    input.addEventListener('click', (e) => e.stopPropagation());
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            e.preventDefault();
            finish(true);
        } else if (e.key === 'Escape') {
            e.preventDefault();
            finish(false);
        }
    });
}
window.startInlineRename = startInlineRename;

/**
 * Starts inline rename on the compact chat instance header title.
 * @param {string} instanceId 
 */
function startHeaderRename(instanceId) {
    const headerTitleSpan = document.getElementById(`instance-header-title-${instanceId}`);
    if (!headerTitleSpan) return;

    const originalName = headerTitleSpan.textContent.trim();
    const input = document.createElement('input');
    input.type = 'text';
    input.value = originalName;
    input.className = 'px-2 py-0.5 border rounded text-sm font-bold bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 border-indigo-400 focus:outline-none focus:ring-1 focus:ring-indigo-500';

    headerTitleSpan.style.display = 'none';
    headerTitleSpan.parentNode.insertBefore(input, headerTitleSpan.nextSibling);
    input.focus();
    input.select();

    let finished = false;
    const finish = (save) => {
        if (finished) return;
        finished = true;
        const val = input.value;
        if (input.parentNode) input.parentNode.removeChild(input);
        headerTitleSpan.style.display = '';
        if (save) {
            commitInstanceRename(instanceId, val, originalName);
        }
    };

    input.addEventListener('blur', () => finish(true));
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            e.preventDefault();
            finish(true);
        } else if (e.key === 'Escape') {
            e.preventDefault();
            finish(false);
        }
    });
}
window.startHeaderRename = startHeaderRename;

// --- GLOBAL EVENT LISTENERS ---

document.addEventListener('themeChanged', () => {
    document.querySelectorAll('[data-overlayscrollbars]').forEach(el => {
        initOverlayScrollbars(el);
    });
});

document.body.addEventListener('htmx:afterSwap', (event) => {
    addCopyButtons();
    // Highlight active tab in sidebar if sidebar was refreshed
    if (event.detail.target && event.detail.target.id === 'tab-bar' && window.activeInstanceId) {
        if (typeof setActiveTab === 'function') {
            setActiveTab(window.activeInstanceId);
        }
    }
});

document.addEventListener('DOMContentLoaded', () => {
    addCopyButtons();

    // Set initial active instance ID from rendered content
    const contentArea = document.getElementById('chat-content-area');
    if (contentArea) {
        const instanceDiv = contentArea.querySelector('[id^="chat-instance-"]');
        if (instanceDiv) {
            window.activeInstanceId = instanceDiv.id.substring(14);
        }
    }

    // Support double-click rename on sidebar conversation names
    const tabBar = document.getElementById('tab-bar');
    if (tabBar) {
        tabBar.addEventListener('dblclick', function (event) {
            const tabNameSpan = event.target.closest('.tab-name');
            if (!tabNameSpan) return;
            const tabContainer = tabNameSpan.closest('.tab-button-container');
            if (!tabContainer) return;
            const instanceId = tabContainer.dataset.instanceId;
            if (instanceId) {
                startInlineRename(instanceId, event);
            }
        });
    }
});

// --- CHAT INPUT KEYBOARD SHORTCUTS ---
// Ctrl+Enter to Send
document.addEventListener('keydown', function(event) {
    if (event.target && event.target.tagName === 'TEXTAREA' && event.target.name === 'user_input') {
        if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
            event.preventDefault();
            const form = event.target.closest('form');
            if (form) {
                const submitButton = form.querySelector('button[type="submit"]');
                if (submitButton && !submitButton.disabled) {
                    submitButton.click();
                }
            }
        } else if (event.key === 'Enter' && !event.shiftKey && !event.altKey) {
            event.stopPropagation();
        }
    }
});
