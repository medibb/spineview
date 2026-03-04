/**
 * Tab Switching Logic for Live / Inflection / Squat / Sit-to-Stand Analysis
 */

/**
 * Switch between analysis tabs
 * @param {string} tabName - 'live', 'inflection', 'squat', or 'sitToStand'
 */
function switchTab(tabName) {
    // All tab buttons and content panels
    const tabs = {
        live: {
            btn: document.getElementById('liveTab'),
            content: document.getElementById('liveContent'),
        },
        inflection: {
            btn: document.getElementById('inflectionTab'),
            content: document.getElementById('inflectionContent'),
        },
        squat: {
            btn: document.getElementById('squatTab'),
            content: document.getElementById('squatContent'),
        },
        sitToStand: {
            btn: document.getElementById('sitToStandTab'),
            content: document.getElementById('sitToStandContent'),
        },
    };

    // Deactivate all tabs
    for (const key in tabs) {
        if (tabs[key].btn) {
            tabs[key].btn.classList.remove('tab-active');
            tabs[key].btn.classList.add('tab-inactive');
        }
        if (tabs[key].content) {
            tabs[key].content.classList.add('hidden');
        }
    }

    // Also handle analysisResults visibility
    const analysisResults = document.getElementById('analysisResults');
    if (tabName === 'live') {
        // Live tab is outside analysisResults, so hide analysisResults
        if (analysisResults) analysisResults.classList.add('hidden');
    } else {
        // For analysis tabs, show analysisResults if data exists
        if (analysisResults && window.analysisData) {
            analysisResults.classList.remove('hidden');
        }
    }

    // Activate selected tab
    const selected = tabs[tabName];
    if (selected) {
        if (selected.btn) {
            selected.btn.classList.remove('tab-inactive');
            selected.btn.classList.add('tab-active');
        }
        if (selected.content) {
            selected.content.classList.remove('hidden');
        }
    }

    // Lazy render for sit-to-stand
    if (tabName === 'sitToStand') {
        if (window.analysisData && window.analysisData.sit_to_stand_analysis) {
            if (!window.sitToStandRendered) {
                if (typeof renderSitToStandAnalysis === 'function') {
                    renderSitToStandAnalysis(window.analysisData.sit_to_stand_analysis);
                    window.sitToStandRendered = true;
                }
            }
        }
    }

    // Live tab: start/stop monitoring automatically
    if (tabName === 'live') {
        if (typeof startMonitoring === 'function') {
            startMonitoring();
        }
    } else {
        if (typeof stopMonitoring === 'function') {
            stopMonitoring();
        }
    }

    // Trigger Plotly resize for visible charts
    setTimeout(() => {
        if (selected && selected.content) {
            const charts = selected.content.querySelectorAll('[id$="Chart"], [id$="Plot"]');
            charts.forEach(el => {
                if (el && el.data) {
                    Plotly.Plots.resize(el);
                }
            });
        }
    }, 100);
}

/**
 * Show tab navigation and switch to analysis tab after file upload
 */
function showTabNavigation() {
    // Tab navigation is always visible now, so just switch to inflection
    switchTab('inflection');
}

/**
 * Hide tab navigation
 */
function hideTabNavigation() {
    const tabNav = document.getElementById('tabNavigation');
    if (tabNav) {
        tabNav.classList.add('hidden');
    }
}
