// static/js/streaming.js

window.sseSources = {};
window.sseConnectionTokens = {};
window.activeInstanceId = null;

/**
 * Connects to an SSE stream for a specific chat instance.
 * @param {string} instanceId 
 * @param {string} targetElementId 
 */
function connectSSE(instanceId, targetElementId) {
    console.log(`==> connectSSE received: instanceId = '${instanceId}', targetElementId = '${targetElementId}'`);
    const targetElement = document.getElementById(targetElementId);
    if (!targetElement) {
        console.error(`SSE target element #${targetElementId} not found!`);
        const statusEl = document.getElementById(`status-${instanceId}`);
        if (statusEl) statusEl.textContent = "Error: Could not find stream display area.";
        enableChatInput(instanceId);
        return;
    }
    
    // Close existing connection if any
    if (window.sseSources[instanceId]) {
         console.log(`Closing existing SSE for ${instanceId}`);
         window.sseSources[instanceId].close();
         delete window.sseSources[instanceId];
    }
    
    // Generate a unique token for this specific stream session
    const token = Date.now() + "-" + Math.random().toString(36).substring(2);
    window.sseConnectionTokens[instanceId] = token;
    
    // Initialize the streaming message container
    targetElement.innerHTML = `
        <div class="mb-3 flex justify-start">
            <div class="bg-gray-100 dark:bg-gray-700 text-gray-900 dark:text-gray-200 p-3 rounded-lg max-w-xl shadow assistant-message relative group">
                <!-- Thoughts Container -->
                <details id="thoughts-${targetElementId}" class="mb-2 hidden group/think border-l-2 border-gray-500 pl-3 ml-1">
                    <summary class="text-xs text-gray-500 cursor-pointer hover:text-gray-300 select-none flex items-center gap-1 list-none outline-none">
                        <span class="transition-transform group-open/think:rotate-90">▶</span>
                        <span class="font-mono uppercase tracking-wider">Reasoning Process</span>
                    </summary>
                    <div class="mt-2 text-xs text-gray-500 font-mono whitespace-pre-wrap leading-relaxed opacity-90" id="thoughts-content-${targetElementId}"></div>
                </details>

                <div class="prose prose-sm max-w-none dark:prose-invert markdown-content" id="prose-${targetElementId}"></div>
                
                <!-- Real-time Status/Tool Info -->
                <div id="status-line-${targetElementId}" class="text-xs italic text-blue-500 dark:text-blue-400 mt-2 hidden flex items-center gap-2">
                     <span class="animate-pulse">●</span>
                     <span id="status-text-${targetElementId}"></span>
                </div>
                <div id="tool-results-${targetElementId}" class="mt-2 space-y-1 hidden border-t border-gray-300 dark:border-gray-600 pt-2"></div>

                <span class="text-xs text-gray-500 block text-right pt-1" id="ts-${targetElementId}">Loading...</span>
            </div>
        </div>
    `;
    
    const proseTarget = document.getElementById(`prose-${targetElementId}`);
    const timestampTarget = document.getElementById(`ts-${targetElementId}`);
    const statusLine = document.getElementById(`status-line-${targetElementId}`);
    const statusText = document.getElementById(`status-text-${targetElementId}`);
    const toolResultsContainer = document.getElementById(`tool-results-${targetElementId}`);
    const chatDisplay = targetElement.closest('[id^="chat-display-"]');
    const streamUrl = `/chat/${instanceId}/stream`;
    
    // Add a snap-to-bottom button if it doesn't exist
    let snapBtn = document.getElementById(`snap-bottom-${instanceId}`);
    if (chatDisplay && !snapBtn) {
        snapBtn = document.createElement('button');
        snapBtn.id = `snap-bottom-${instanceId}`;
        snapBtn.type = 'button';
        snapBtn.className = "fixed bottom-24 right-8 bg-blue-600 text-white p-2 rounded-full shadow-lg opacity-0 transition-opacity duration-300 hover:bg-blue-700 z-50";
        snapBtn.innerHTML = "↓";
        snapBtn.onclick = () => {
            chatDisplay.scrollTop = chatDisplay.scrollHeight;
        };
        chatDisplay.parentElement.appendChild(snapBtn);
        
        chatDisplay.onscroll = () => {
            const threshold = 100;
            const position = chatDisplay.scrollTop + chatDisplay.clientHeight;
            const height = chatDisplay.scrollHeight;
            if (height - position > threshold) {
                snapBtn.classList.remove('opacity-0');
            } else {
                snapBtn.classList.add('opacity-0');
            }
        };
    }

    console.log("Attempting SSE connection to:", streamUrl);
    const evtSource = new EventSource(streamUrl);
    window.sseSources[instanceId] = evtSource;
    
    let currentMessageContent = ""; // Buffer for full message

    evtSource.onmessage = function(event) {
        if (window.sseConnectionTokens[instanceId] !== token) {
            console.log(`Stale SSE message ignored for ${instanceId}`);
            evtSource.close();
            return;
        }
        try {
            const data = JSON.parse(event.data);
            
            if (data.type === 'thinking') {
                 const thoughtsContainer = document.getElementById(`thoughts-${targetElementId}`);
                 const thoughtsContent = document.getElementById(`thoughts-content-${targetElementId}`);
                 if (thoughtsContainer && thoughtsContent) {
                     thoughtsContainer.classList.remove('hidden');
                     thoughtsContent.textContent += data.content;
                 }
            } else if (data.type === 'status') {
                if (statusLine && statusText) {
                    statusLine.classList.remove('hidden');
                    statusText.textContent = data.content;
                }
            } else if (data.type === 'tool_result') {
                if (toolResultsContainer) {
                    toolResultsContainer.classList.remove('hidden');
                    const resDiv = document.createElement('div');
                    resDiv.className = "text-[10px] bg-yellow-50 dark:bg-yellow-900/30 p-1 rounded border border-yellow-200 dark:border-yellow-800 font-mono";
                    resDiv.innerHTML = `<strong class="text-yellow-700 dark:text-yellow-400">🔧 ${data.content.name}</strong>: ${data.content.result_preview}`;
                    toolResultsContainer.appendChild(resDiv);
                }
            } else if (data.type === 'chunk') {
                // Smart Scroll Logic: Check if user is at bottom BEFORE updating
                let shouldScroll = false;
                if (chatDisplay) {
                    const threshold = 50; // pixels from bottom
                    const position = chatDisplay.scrollTop + chatDisplay.clientHeight;
                    const height = chatDisplay.scrollHeight;
                    shouldScroll = (height - position) < threshold;
                }

                // Accumulate and Render
                currentMessageContent += data.content;
                if (typeof marked !== 'undefined') {
                    proseTarget.innerHTML = marked.parse(currentMessageContent);
                } else {
                    proseTarget.textContent = currentMessageContent;
                }
                
                if (timestampTarget) timestampTarget.textContent = 'Streaming...';
                
                if (shouldScroll && chatDisplay) {
                    chatDisplay.scrollTop = chatDisplay.scrollHeight;
                }

            } else if (data.type === 'finish' || data.type === 'stopped') {
                evtSource.close();
                delete window.sseSources[instanceId];
                
                // Final consistency check (refreshes whole message turn to ensure correct formatting/icons)
                if (typeof htmx !== 'undefined') {
                    htmx.ajax('GET', `/chat/${instanceId}/last_message`, { target: `#${targetElementId}`, swap: 'outerHTML' })
                        .then(() => {
                            fetch(`/chat/${instanceId}/save`, { method: 'POST' });
                            
                            // AUTO-RENAME logic for first turn
                            fetch(`/chat/${instanceId}/auto-rename`, { method: 'POST' })
                                .then(res => res.json())
                                .then(data => {
                                    if (data.status === 'success' && data.new_name) {
                                        const tabNameEl = document.querySelector(`#tab-button-${instanceId} .tab-name`);
                                        if (tabNameEl) {
                                            tabNameEl.textContent = data.new_name;
                                        }
                                        const headerTitleEl = document.getElementById(`instance-header-title-${instanceId}`);
                                        if (headerTitleEl) {
                                            headerTitleEl.textContent = data.new_name;
                                        }
                                        if (typeof window.refreshSidebarConversations === 'function') {
                                            window.refreshSidebarConversations(instanceId);
                                        }
                                    }
                                });

                            enableChatInput(instanceId);
                            if (window.addCopyButtons) window.addCopyButtons(); 
                        });
                } else {
                    enableChatInput(instanceId);
                }
                    
            } else if (data.type === 'error') {
                evtSource.close();
                delete window.sseSources[instanceId];
                targetElement.innerHTML = `<div class="mb-3"><div class="bg-red-100 dark:bg-red-900/50 text-red-700 dark:text-red-300 p-3 rounded-lg border border-red-300 dark:border-red-700 shadow error-message-card"><strong>Error:</strong> ${data.content || 'Unknown stream error.'}</div></div>`;
                enableChatInput(instanceId);
            }
        } catch (e) { console.error("Error processing SSE message:", e, event.data); }
    };
    
    evtSource.onerror = function(err) {
        if (window.sseConnectionTokens[instanceId] !== token) { return; }
        console.error(`EventSource connection failed for ${instanceId}:`, err);
        targetElement.innerHTML = `<div class="mb-3"><div class="bg-red-100 dark:bg-red-900/50 text-red-700 dark:text-red-300 p-3 rounded-lg border border-red-300 dark:border-red-700 shadow error-message-card"><strong>Error:</strong> Stream connection failed.</div></div>`;
        if (window.sseSources[instanceId]) { window.sseSources[instanceId].close(); delete window.sseSources[instanceId]; }
        enableChatInput(instanceId);
    };
}

/**
 * Enables all input elements for a chat instance.
 * @param {string} instanceId 
 */
function enableChatInput(instanceId) {
    const instanceDiv = document.getElementById(`chat-instance-${instanceId}`);
    if (!instanceDiv) return;
    instanceDiv.querySelectorAll('textarea, button, select, input').forEach(el => el.removeAttribute('disabled'));
    const stopButton = instanceDiv.querySelector("button[hx-post*='/stop']");
    if (stopButton) stopButton.setAttribute('disabled', 'true');
}

/**
 * Disables all input elements for a chat instance.
 * @param {string} instanceId 
 */
function disableChatInput(instanceId) {
    const instanceDiv = document.getElementById(`chat-instance-${instanceId}`);
    if (!instanceDiv) return;
    instanceDiv.querySelectorAll('textarea, button, select, input').forEach(el => el.setAttribute('disabled', 'true'));
    const stopButton = instanceDiv.querySelector("button[hx-post*='/stop']");
    if (stopButton) stopButton.removeAttribute('disabled');
}

/**
 * Sets the active visual state for a conversation in the sidebar.
 * @param {string} instanceId 
 */
function setActiveTab(instanceId) {
    if (!instanceId) return;
    window.activeInstanceId = instanceId;
    document.querySelectorAll('#tab-bar .tab-button').forEach(b => {
        b.classList.remove(
            'active',
            'bg-indigo-50',
            'dark:bg-indigo-950/60',
            'text-indigo-700',
            'dark:text-indigo-200',
            'font-semibold',
            'border-l-2',
            'border-indigo-500'
        );
        b.classList.add('text-gray-700', 'dark:text-gray-300', 'hover:bg-gray-100', 'dark:hover:bg-gray-800/70');
    });
    const activeButton = document.getElementById(`tab-button-${instanceId}`);
    if (activeButton) {
        activeButton.classList.remove('text-gray-700', 'dark:text-gray-300', 'hover:bg-gray-100', 'dark:hover:bg-gray-800/70');
        activeButton.classList.add(
            'active',
            'bg-indigo-50',
            'dark:bg-indigo-950/60',
            'text-indigo-700',
            'dark:text-indigo-200',
            'font-semibold',
            'border-l-2',
            'border-indigo-500'
        );
    }
}

/**
 * Legacy helper kept for compatibility if addTab is triggered; refreshes sidebar and selects instance.
 * @param {string} instanceId 
 * @param {string} name 
 */
function addTabButton(instanceId, name) {
    window.activeInstanceId = instanceId;
    if (typeof window.refreshSidebarConversations === 'function') {
        window.refreshSidebarConversations(instanceId);
    }
    if (typeof htmx !== 'undefined') {
        htmx.ajax('GET', `/chat/${instanceId}`, { target: '#chat-content-area', swap: 'innerHTML' });
    }
}

// --- HTMX Global Event Listeners ---

document.body.addEventListener('htmx:beforeRequest', function(event) {
    // Disable input when sending a message
    if (event.detail.requestConfig.verb === 'post' && event.detail.requestConfig.path.includes('/send')) {
        const instanceId = event.detail.requestConfig.path.split('/')[2];
        disableChatInput(instanceId);
    }
});

document.body.addEventListener('htmx:afterOnLoad', function(event) {
    // Handle HX-Trigger headers for custom events
    const triggerHeader = event.detail.xhr.getResponseHeader('HX-Trigger');
    if (triggerHeader) {
        try {
            let triggers;
            try {
                triggers = JSON.parse(triggerHeader);
            } catch(e) {
                triggers = {};
                triggers[triggerHeader] = {};
            }

            for (const triggerName in triggers) {
                const data = triggers[triggerName] || {};
                if (triggerName.startsWith('startSSE-')) {
                    connectSSE(triggerName.substring(9), data.target_id);
                } else if (triggerName === 'addTab') {
                    addTabButton(data.id, data.name);
                } else if (triggerName === 'setActiveInstance') {
                    if (data.id) {
                        setActiveTab(data.id);
                    }
                } else if (triggerName === 'refreshSidebar') {
                    const targetActiveId = data.active_id || window.activeInstanceId;
                    if (typeof window.refreshSidebarConversations === 'function') {
                        window.refreshSidebarConversations(targetActiveId);
                    }
                } else if (triggerName === 'conversationArchived') {
                    const archivedId = data.archived_id;
                    const nextId = data.next_id;
                    // Check if the archived conversation was currently displayed
                    const currentDisplayed = document.getElementById(`chat-instance-${archivedId}`);
                    if (currentDisplayed || window.activeInstanceId === archivedId) {
                        if (nextId && typeof htmx !== 'undefined') {
                            window.activeInstanceId = nextId;
                            htmx.ajax('GET', `/chat/${nextId}`, { target: '#chat-content-area', swap: 'innerHTML' });
                        } else {
                            window.activeInstanceId = null;
                            const contentArea = document.getElementById('chat-content-area');
                            if (contentArea) {
                                contentArea.innerHTML = `
                                    <div class="flex flex-col items-center justify-center h-[60vh] text-center p-6 bg-white dark:bg-gray-900 rounded-xl border border-gray-200 dark:border-gray-800 shadow-sm">
                                        <div class="text-4xl mb-3">🏢</div>
                                        <h2 class="text-lg font-bold text-gray-800 dark:text-gray-200">No Open Conversation Selected</h2>
                                        <p class="text-xs text-gray-500 dark:text-gray-400 mt-1 max-w-md">
                                            Create a new conversation from the left sidebar, or reopen a closed session from the <strong>Closed / History</strong> drawer.
                                        </p>
                                    </div>
                                `;
                            }
                        }
                    }
                } else if (triggerName === 'projectChanged') {
                    const select = document.getElementById('project-root-select');
                    if (select && typeof htmx !== 'undefined') {
                        htmx.trigger(select, 'refreshProjectList');
                    }
                    if (typeof window.refreshSidebarConversations === 'function') {
                        window.refreshSidebarConversations(window.activeInstanceId);
                    }
                } else if (triggerName === 'refreshProjectList') {
                    const select = document.getElementById('project-root-select');
                    if (select && typeof htmx !== 'undefined') {
                        htmx.trigger(select, 'refreshProjectList');
                    }
                    if (typeof window.refreshSidebarConversations === 'function') {
                        window.refreshSidebarConversations(window.activeInstanceId);
                    }
                }
            }
        } catch (e) { console.error("Error processing HX-Trigger JSON:", e); }
    }
    
    // Handle tab active state when a chat instance is loaded directly
    const contentArea = document.getElementById('chat-content-area');
    if (contentArea) {
        const instanceDiv = contentArea.querySelector('[id^="chat-instance-"]');
        if (instanceDiv) {
            const loadedId = instanceDiv.id.substring(14);
            setActiveTab(loadedId);
        }
    }
});

document.body.addEventListener('htmx:responseError', function(event) {
    // Re-enable input on error
    const pathParts = event.detail.pathInfo.requestPath.split('/');
    if (pathParts.length > 2) {
        const instanceId = pathParts[2];
        enableChatInput(instanceId);
    }
});
