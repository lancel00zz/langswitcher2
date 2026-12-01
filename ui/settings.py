"""
Settings Window UI

Compact General and Advanced preferences with a temporary live flag preview.
"""

import json
import logging
import math
from concurrent.futures import ThreadPoolExecutor
from html import escape
from PyObjCTools import AppHelper
from Cocoa import (
    NSAlert,
    NSAlertFirstButtonReturn,
    NSApp,
    NSWindow,
    NSBackingStoreBuffered,
    NSButton,
    NSOpenPanel,
    NSModalResponseOK,
    NSTextField,
    NSRunningApplication,
    NSApplicationActivateIgnoringOtherApps,
    NSObject,
    NSMakeRect,
    NSMinYEdge,
    NSMaxYEdge,
    NSWindowStyleMaskTitled,
    NSWindowStyleMaskClosable,
)
import objc
from WebKit import WKWebView

from config import Config
from flag_assets import FlagAssetStore
from ui.eligible_keys import eligible_key_pairs, make_key_popover
from version import __app_name__


class MessageHandler(NSObject):
    """Handles JavaScript messages from WebView"""
    
    def initWithCallback_(self, callback):
        self = objc.super(MessageHandler, self).init()
        if self:
            self.callback = callback
        return self
    
    def userContentController_didReceiveScriptMessage_(self, controller, message):
        """Called when JavaScript sends a message"""
        self.callback(message.body())


class PrefsWindow(NSObject):
    """WebView-based preferences window"""
    
    def initWithConfig_(self, config: Config):
        """Initialize with configuration"""
        self = objc.super(PrefsWindow, self).init()
        if not self:
            return None
        
        self.config = config
        
        self.on_save = None
        self.on_flag_preview = None
        self.on_open_log = None
        self._selected_pane = "general"
        self._flag_asset_store = FlagAssetStore()
        self._flag_assets = {lang: getattr(config.flag_overlay, f'{lang}_image', '') for lang in ('en', 'fr')}
        self._asset_thumbnails = {}
        for lang, identifier in self._flag_assets.items():
            asset = self._flag_asset_store.describe(identifier) if identifier else None
            self._asset_thumbnails[lang] = asset.thumbnail if asset else ''
        self._asset_executor = None
        self._asset_session = 0
        self._asset_generation = {'en': 0, 'fr': 0}
        self._asset_busy = set()
        self._flag_preview_active = False
        self._flag_preview_language = None
        self._preview_session = 0
        self._window_open = False
        self._saving = False
        self._webview_loaded = False
        self._pending_flag_enabled = None
        self._eligible_keys_popover = None

        # Create window
        WIDTH, HEIGHT = 560, 680
        rect = NSMakeRect(0, 0, WIDTH, HEIGHT)
        self.win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect,
            NSWindowStyleMaskTitled | NSWindowStyleMaskClosable,
            NSBackingStoreBuffered,
            False
        )
        self.win.setTitle_(f"{__app_name__} Settings")
        self.win.setReleasedWhenClosed_(False)
        self.win.setDelegate_(self)
        self.win.center()
        
        self.__build_ui()
        
        return self
    
    def __build_ui(self):
        """Build WebView UI"""
        content = self.win.contentView()
        W, H = content.frame().size.width, content.frame().size.height
        
        # Create WebView
        webview_rect = NSMakeRect(0, 60, W, H - 60)
        self.webview = WKWebView.alloc().initWithFrame_(webview_rect)
        self.webview.setNavigationDelegate_(self)
        
        # Setup message handler for JavaScript communication
        message_handler = MessageHandler.alloc().initWithCallback_(self.handle_save)
        self.webview.configuration().userContentController().addScriptMessageHandler_name_(
            message_handler, "saveHandler"
        )
        
        # Load HTML
        html = self.__generate_html()
        self.webview.loadHTMLString_baseURL_(html, None)
        
        content.addSubview_(self.webview)
        
        # Bottom buttons
        save_btn = NSButton.alloc().initWithFrame_(NSMakeRect(W - 110, 14, 90, 32))
        save_btn.setTitle_("Save")
        save_btn.setBezelStyle_(1)
        save_btn.setKeyEquivalent_("\r")
        save_btn.setTarget_(self)
        save_btn.setAction_("save:")
        content.addSubview_(save_btn)
        self._save_button = save_btn
        
        cancel_btn = NSButton.alloc().initWithFrame_(NSMakeRect(W - 210, 14, 90, 32))
        cancel_btn.setTitle_("Cancel")
        cancel_btn.setBezelStyle_(1)
        cancel_btn.setKeyEquivalent_("\x1b")
        cancel_btn.setTarget_(self)
        cancel_btn.setAction_("cancel:")
        content.addSubview_(cancel_btn)
    
    def __generate_html(self):
        """Keep all editable fields in one form while showing one pane at a time."""
        positions = (
            ("center", "Center"), ("top_left", "Top Left"),
            ("top_right", "Top Right"), ("bottom_left", "Bottom Left"),
            ("bottom_right", "Bottom Right"),
        )
        position_options = "\n".join(
            f'<option value="{value}"{" selected" if self.config.flag_overlay.position == value else ""}>{label}</option>'
            for value, label in positions
        )
        selected_pane = json.dumps(self._selected_pane)
        flag_assets = json.dumps(self._flag_assets)
        flag_thumbnails = json.dumps(self._asset_thumbnails)
        return f"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root {{
    color-scheme: light dark;
    font: 13px -apple-system, BlinkMacSystemFont, sans-serif;
    --background: #f5f5f7;
    --group: #fff;
    --border: rgba(0, 0, 0, .10);
    --secondary: #626269;
}}
@media (prefers-color-scheme: dark) {{
    :root {{
        --background: #242426;
        --group: #303033;
        --border: rgba(255, 255, 255, .12);
        --secondary: #b3b3bb;
    }}
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; color: CanvasText; background: var(--background); }}
button, input, select {{ font: inherit; accent-color: AccentColor; }}
button, select, input[type="checkbox"], input[type="range"], summary {{ cursor: pointer; }}
button {{ padding: 4px 11px; min-height: 26px; }}
:focus-visible {{ outline: 3px solid Highlight; outline-offset: 3px; }}
[hidden] {{ display: none !important; }}
.tabs {{
    position: sticky; top: 0; z-index: 1;
    display: flex; justify-content: center; gap: 3px;
    padding: 13px 20px 12px; background: var(--background);
    border-bottom: 1px solid var(--border);
}}
.tabs button {{
    min-width: 105px; border: 1px solid transparent;
    border-radius: 7px; background: transparent; color: inherit;
}}
.tabs button[aria-selected="true"] {{
    background: var(--group); border-color: var(--border);
    box-shadow: 0 1px 2px rgba(0,0,0,.05); font-weight: 600;
}}
main {{ padding: 14px 22px 12px; }}
h2 {{ font-size: 13px; margin: 0 0 8px 2px; font-weight: 600; }}
.group {{
    background: var(--group); border: 1px solid var(--border);
    border-radius: 10px; padding: 0 14px; margin-bottom: 12px;
}}
.row {{
    display: flex; align-items: center; justify-content: space-between;
    gap: 16px; min-height: 36px; padding: 7px 0;
}}
.row + .row {{ border-top: 1px solid var(--border); }}
.label {{ flex: 1; min-width: 0; }}
.hint {{ font-size: 11px; line-height: 1.45; color: var(--secondary); margin: 4px 0 0; }}
.helper {{ font-size: 11px; color: var(--secondary); line-height: 1.5; margin: -8px 2px 15px; }}
.toggle {{ width: 17px; height: 17px; margin: 0; flex: 0 0 auto; }}
.feature-title {{ font-weight: 600; }}
.feature-switch {{
    -webkit-appearance: none; appearance: none; position: relative;
    width: 34px; height: 20px; margin: 0; flex: 0 0 auto;
    border: 1px solid rgba(0, 0, 0, .12); border-radius: 12px;
    background: #b7b7bd;
}}
.feature-switch::before {{
    content: ''; position: absolute; top: 1px; left: 1px;
    width: 16px; height: 16px; border-radius: 50%; background: #fff;
    box-shadow: 0 1px 2px rgba(0, 0, 0, .2);
}}
.feature-switch:checked {{ background: #007aff; background: AccentColor; }}
.feature-switch:checked::before {{ transform: translateX(14px); }}
@media (prefers-color-scheme: dark) {{
    .feature-switch:not(:checked) {{ background: #66666d; }}
}}
.flag-controls {{
    border: 0; border-top: 1px solid var(--border);
    padding: 0; margin: 0; min-width: 0;
}}
.flag-controls:disabled {{ opacity: .5; }}
.flag-controls :disabled {{ cursor: default; }}
.test-actions {{ display: flex; align-items: center; flex-wrap: wrap; gap: 14px; }}
.test-link {{ border: 0; background: transparent; padding: 2px 0; color: LinkText; text-decoration: underline; }}
.test-link:disabled {{ color: var(--secondary); }}
.slider-control {{ display: flex; align-items: center; gap: 10px; width: 252px; }}
.slider-control input {{ width: 100%; min-width: 0; }}
.slider-control output {{ min-width: 36px; text-align: right; font-variant-numeric: tabular-nums; }}
select {{ width: 160px; }}
input[type="number"] {{ width: 72px; text-align: right; padding: 3px 5px; }}
summary {{ padding: 12px 0; font-weight: 500; }}
.diagnostics {{ margin: 0; padding: 0 0 12px; }}
.diagnostics dt {{ font-size: 11px; color: var(--secondary); margin-top: 10px; }}
.diagnostics dd {{ margin: 3px 0 0; font-size: 11px; overflow-wrap: anywhere; user-select: text; }}
.open-log {{ margin-bottom: 14px; }}
.flag-image-row {{ gap: 12px; min-height: 51px; }}
.flag-image-choice {{ display: flex; align-items: center; gap: 10px; min-width: 0; flex: 1; }}
.flag-thumbnail {{
    display: flex; align-items: center; justify-content: center;
    width: 24px; height: 16px; flex: 0 0 24px;
}}
.flag-thumbnail img {{ display: block; width: 24px; height: 16px; object-fit: contain; }}
.flag-default {{ display: block; position: relative; width: 24px; height: 16px; }}
.flag-default-en {{ background: repeating-linear-gradient(to bottom, #b22234 0, #b22234 1.23px, #fff 1.23px, #fff 2.46px); }}
.flag-default-en::before {{ content: ''; position: absolute; top: 0; left: 0; width: 10px; height: 8.6px; background: #3c3b6e; }}
.flag-default-fr {{ background: linear-gradient(to right, #002654 0, #002654 33.333%, #fff 33.333%, #fff 66.667%, #ed2939 66.667%); }}
.flag-image-label {{ min-width: 0; }}
.flag-image-status {{ margin: 2px 0 0; font-size: 11px; line-height: 1.35; color: var(--secondary); }}
.flag-image-actions {{ display: flex; align-items: center; gap: 6px; flex: 0 0 auto; }}
.flag-image-actions button {{ font-size: 11px; padding: 3px 8px; }}
code {{ font: 11px ui-monospace, Menlo, monospace; }}
</style>
</head>
<body>
<nav class="tabs" role="tablist" aria-label="Settings">
    <button type="button" role="tab" id="tab-general" aria-controls="pane-general" aria-selected="true"
        onclick="showPane('general')">General</button>
    <button type="button" role="tab" id="tab-advanced" aria-controls="pane-advanced" aria-selected="false" tabindex="-1"
        onclick="showPane('advanced')">Advanced</button>
</nav>
<main>
<section id="pane-general" role="tabpanel" aria-labelledby="tab-general">
    <div class="group">
        <div class="row">
            <div class="label">
                <label class="feature-title" for="frustration.enabled">Backspace Correction</label>
                <p class="hint">Type a special key, press Backspace, then retype it within 2.5 seconds to switch layouts automatically. Example: <code>/ → Backspace → é</code>.</p>
                <button class="test-link" type="button" aria-haspopup="dialog" onclick="showEligibleKeys(this)">see eligible special keys</button>
            </div>
            <input class="feature-switch" type="checkbox" role="switch" id="frustration.enabled" {'checked' if self.config.frustration.enabled else ''}>
        </div>
    </div>
    <div class="group">
        <div class="row">
            <div class="label">
                <label class="feature-title" for="flag_overlay.enabled">Briefly show flag when switching keyboard layout</label>
            </div>
            <input class="feature-switch" type="checkbox" role="switch" id="flag_overlay.enabled" onchange="updateFlagControls();" {'checked' if self.config.flag_overlay.enabled else ''}>
        </div>
        <fieldset class="flag-controls" id="flag-appearance-controls" aria-label="Flag appearance" {'' if self.config.flag_overlay.enabled else 'disabled'}>
        <div class="row">
            <div class="label">
                <div class="test-actions">
                    <button class="test-link" id="flag-test-en" type="button" onclick="testFlag('en')">Test English flag</button>
                    <button class="test-link" id="flag-test-fr" type="button" onclick="testFlag('fr')">Test French flag</button>
                    <button class="test-link" id="flag-stop-test" type="button" onclick="stopFlagTest()" hidden>Stop test</button>
                </div>
                <p class="hint">Tests use the display time below.</p>
            </div>
        </div>
        <div class="row">
            <label class="label" for="flag_overlay.size_percent">Size</label>
            <div class="slider-control">
                <input type="range" id="flag_overlay.size_percent" min="50" max="400" step="5" value="{self.config.flag_overlay.size_percent}"
                    oninput="document.getElementById('flag-size-value').textContent = this.value + '%'; updateFlagPreview();">
                <output id="flag-size-value" for="flag_overlay.size_percent">{self.config.flag_overlay.size_percent}%</output>
            </div>
        </div>
        <div class="row">
            <label class="label" for="flag_overlay.position">Position</label>
            <select id="flag_overlay.position" onchange="updateFlagPreview();">{position_options}</select>
        </div>
        <div class="row">
            <label class="label" for="flag_overlay.opacity_percent">Opacity</label>
            <div class="slider-control">
                <input type="range" id="flag_overlay.opacity_percent" min="20" max="100" step="5" value="{self.config.flag_overlay.opacity_percent}"
                    oninput="document.getElementById('flag-opacity-value').textContent = this.value + '%'; updateFlagPreview();">
                <output id="flag-opacity-value" for="flag_overlay.opacity_percent">{self.config.flag_overlay.opacity_percent}%</output>
            </div>
        </div>
        <div class="row">
            <label class="label" for="flag_overlay.duration_seconds">Display Time</label>
            <div class="slider-control">
                <input type="range" id="flag_overlay.duration_seconds" min="0.1" max="5" step="0.1" value="{self.config.flag_overlay.duration_seconds}"
                    oninput="document.getElementById('flag-duration-value').textContent = Number(this.value).toFixed(1) + ' s'; updateFlagPreview();">
                <output id="flag-duration-value" for="flag_overlay.duration_seconds">{self.config.flag_overlay.duration_seconds:.1f} s</output>
            </div>
        </div>
        </fieldset>
    </div>
    <div class="group">
        <div class="row"><div class="label"><span class="feature-title">Custom Flag Images</span>
            <p class="hint">PNG, JPG, or GIF. Recommended size: 3000 × 2000 px.</p>
        </div></div>
        <fieldset class="flag-controls" id="flag-image-controls" aria-label="Flag images">
            <div class="row flag-image-row" id="flag-image-row-en">
                <div class="flag-image-choice">
                    <span class="flag-thumbnail">
                        <span class="flag-default flag-default-en" id="flag-default-en" role="img" aria-label="Default U.S. flag"></span>
                        <img id="flag-thumbnail-en" alt="Selected English flag" hidden>
                    </span>
                    <div class="flag-image-label"><span>English</span><p class="flag-image-status" id="flag-image-status-en" aria-live="polite">Default</p></div>
                </div>
                <div class="flag-image-actions">
                    <button type="button" onclick="postAction('choose_flag_file', {{lang: 'en'}})" aria-label="Choose an English flag image">Choose File…</button>
                    <button type="button" onclick="postAction('choose_flag_url', {{lang: 'en'}})" aria-label="Load an English flag image from a URL">URL…</button>
                    <button type="button" onclick="postAction('reset_flag_asset', {{lang: 'en'}})" aria-label="Use the default English flag">Default</button>
                </div>
            </div>
            <div class="row flag-image-row" id="flag-image-row-fr">
                <div class="flag-image-choice">
                    <span class="flag-thumbnail">
                        <span class="flag-default flag-default-fr" id="flag-default-fr" role="img" aria-label="Default French flag"></span>
                        <img id="flag-thumbnail-fr" alt="Selected French flag" hidden>
                    </span>
                    <div class="flag-image-label"><span>French</span><p class="flag-image-status" id="flag-image-status-fr" aria-live="polite">Default</p></div>
                </div>
                <div class="flag-image-actions">
                    <button type="button" onclick="postAction('choose_flag_file', {{lang: 'fr'}})" aria-label="Choose a French flag image">Choose File…</button>
                    <button type="button" onclick="postAction('choose_flag_url', {{lang: 'fr'}})" aria-label="Load a French flag image from a URL">URL…</button>
                    <button type="button" onclick="postAction('reset_flag_asset', {{lang: 'fr'}})" aria-label="Use the default French flag">Default</button>
                </div>
            </div>
        </fieldset>
    </div>
</section>
<section id="pane-advanced" role="tabpanel" aria-labelledby="tab-advanced" hidden>
    <h2>Language Detection</h2>
    <p class="helper">Controls when LangSwitcher automatically switches keyboard layouts.</p>
    <div class="group">
        <input type="hidden" id="detection.buffer_size" value="{self.config.detection.buffer_size}">
        <div class="row">
            <div class="label">
                <label for="detection.switch_threshold">Detections Required to Switch</label>
                <p class="hint">Clear detections needed in a row; unsure words are skipped.</p>
            </div>
            <input type="number" min="1" id="detection.switch_threshold" value="{self.config.detection.switch_threshold}">
        </div>
        <div class="row">
            <div class="label">
                <label for="detection.min_word_length">Minimum Word Length</label>
                <p class="hint">Only analyse words with at least this many characters.</p>
            </div>
            <input type="number" min="1" id="detection.min_word_length" value="{self.config.detection.min_word_length}">
        </div>
        <div class="row">
            <div class="label">
                <label for="detection.model_confidence_threshold">Minimum Detection Confidence</label>
                <p class="hint">Minimum model score (0.65 = 65%); lower scores are ignored.</p>
            </div>
            <input type="number" min="0" max="1" step="0.01" id="detection.model_confidence_threshold" value="{self.config.detection.model_confidence_threshold}">
        </div>
        <div class="row">
            <div class="label">
                <label for="detection.fallback_to_buffer_on_ambiguous">Use Recent Language When Uncertain</label>
                <p class="hint">Reuse the last detected language; unsure words don't count.</p>
            </div>
            <input class="toggle" type="checkbox" id="detection.fallback_to_buffer_on_ambiguous" {'checked' if self.config.detection.fallback_to_buffer_on_ambiguous else ''}>
        </div>
    </div>
    <details class="group">
        <summary>Diagnostics</summary>
        <dl class="diagnostics">
            <dt>Eligible Physical Keys (U.S. Labels)</dt><dd><code>/ . [ ] ` , ; ' &#92; 6</code></dd>
            <dt>Detection Languages</dt><dd>{escape(', '.join(self.config.language.detection_langs))}</dd>
            <dt>English Dictionary</dt><dd>{escape(self.config.language.dict_langs.get('en', 'N/A'))}</dd>
            <dt>English Layout</dt><dd>{escape(self.config.language.layouts['en'][0])}</dd>
            <dt>French Dictionary</dt><dd>{escape(self.config.language.dict_langs.get('fr', 'N/A'))}</dd>
            <dt>French Layout</dt><dd>{escape(self.config.language.layouts['fr'][0])}</dd>
            <dt>Debug Log</dt><dd>{escape(self.config.app.debug_log_path)}</dd>
        </dl>
        <button class="open-log" type="button" onclick="postAction('open_debug_log')">Open Debug Log</button>
    </details>
</section>
</main>
<script>
let flagPreviewActive = false;
let flagPreviewSession = 0;
let flagPreviewLanguage = null;
const flagAssets = {flag_assets};
const flagThumbnails = {flag_thumbnails};
const flagAssetBusy = {{en: false, fr: false}};

function postAction(action, extra = {{}}) {{
    window.webkit.messageHandlers.saveHandler.postMessage({{action, session: flagPreviewSession, ...extra}});
}}

function showEligibleKeys(link) {{
    const rect = link.getBoundingClientRect();
    postAction('show_eligible_keys', {{anchor: {{x: rect.x, y: rect.y, width: rect.width, height: rect.height}}}});
}}

function showPane(pane, notify = true) {{
    if (!['general', 'advanced'].includes(pane)) return;
    for (const name of ['general', 'advanced']) {{
        const selected = name === pane;
        const tab = document.getElementById('tab-' + name);
        tab.setAttribute('aria-selected', String(selected));
        tab.tabIndex = selected ? 0 : -1;
        document.getElementById('pane-' + name).hidden = !selected;
    }}
    window.scrollTo(0, 0);
    if (notify) postAction('settings_pane_changed', {{pane}});
}}

document.querySelector('[role="tablist"]').addEventListener('keydown', (event) => {{
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const current = document.getElementById('tab-general').getAttribute('aria-selected') === 'true' ? 'general' : 'advanced';
    const target = event.key === 'Home' ? 'general' : event.key === 'End' ? 'advanced' : current === 'general' ? 'advanced' : 'general';
    showPane(target);
    document.getElementById('tab-' + target).focus();
}});
showPane({selected_pane}, false);

function setFlagPreviewState(active, session, language = null) {{
    flagPreviewActive = Boolean(active) && document.getElementById('flag_overlay.enabled').checked;
    flagPreviewSession = session;
    if (['en', 'fr'].includes(language)) flagPreviewLanguage = language;
    if (!flagPreviewActive) flagPreviewLanguage = null;
    document.getElementById('flag-stop-test').hidden = !flagPreviewActive;
}}

function updateFlagControls(notify = true) {{
    const enabled = document.getElementById('flag_overlay.enabled').checked;
    document.getElementById('flag-appearance-controls').disabled = !enabled;
    if (!enabled) {{
        setFlagPreviewState(false, flagPreviewSession);
        if (notify) postAction('flag_preview_toggle', {{active: false, values: flagPreviewValues()}});
    }}
}}

function testFlag(language) {{
    if (!['en', 'fr'].includes(language) || !document.getElementById('flag_overlay.enabled').checked) return;
    setFlagPreviewState(true, flagPreviewSession, language);
    postAction('flag_preview_toggle', {{active: true, language, values: flagPreviewValues()}});
}}

function stopFlagTest() {{
    setFlagPreviewState(false, flagPreviewSession);
    postAction('flag_preview_toggle', {{active: false, values: flagPreviewValues()}});
}}

function flagPreviewValues() {{
    return {{
        'flag_overlay.enabled': document.getElementById('flag_overlay.enabled').checked,
        'flag_overlay.size_percent': document.getElementById('flag_overlay.size_percent').value,
        'flag_overlay.position': document.getElementById('flag_overlay.position').value,
        'flag_overlay.opacity_percent': document.getElementById('flag_overlay.opacity_percent').value,
        'flag_overlay.duration_seconds': document.getElementById('flag_overlay.duration_seconds').value,
        'flag_overlay.en_image': flagAssets.en,
        'flag_overlay.fr_image': flagAssets.fr,
    }};
}}

function renderFlagAsset(lang) {{
    if (!['en', 'fr'].includes(lang)) return;
    const thumbnail = flagThumbnails[lang] || '';
    const custom = Boolean(flagAssets[lang]);
    const image = document.getElementById('flag-thumbnail-' + lang);
    image.hidden = !custom || !thumbnail;
    document.getElementById('flag-default-' + lang).hidden = custom && Boolean(thumbnail);
    if (custom && thumbnail) image.src = thumbnail;
    else image.removeAttribute('src');
    document.getElementById('flag-image-status-' + lang).textContent = flagAssetBusy[lang]
        ? 'Importing…' : custom ? thumbnail ? 'Custom image' : 'Unavailable; using default' : 'Default';
}}

function setFlagAsset(lang, identifier, thumbnail) {{
    if (!['en', 'fr'].includes(lang)) return;
    flagAssets[lang] = identifier || '';
    flagThumbnails[lang] = thumbnail || '';
    renderFlagAsset(lang);
    updateFlagPreview();
}}

function setFlagAssetBusy(lang, busy) {{
    if (!['en', 'fr'].includes(lang)) return;
    flagAssetBusy[lang] = Boolean(busy);
    for (const button of document.getElementById('flag-image-row-' + lang).querySelectorAll('button')) {{
        button.disabled = flagAssetBusy[lang];
    }}
    renderFlagAsset(lang);
}}

function updateFlagPreview() {{
    if (!flagPreviewActive || !document.getElementById('flag_overlay.enabled').checked) return;
    postAction('flag_preview_update', {{language: flagPreviewLanguage, values: flagPreviewValues()}});
}}

function getFormValues() {{
    const getValue = (id) => {{
        const el = document.getElementById(id);
        return el.type === 'checkbox' ? el.checked : el.value;
    }};
    return {{
        'flag_overlay.enabled': getValue('flag_overlay.enabled'),
        'flag_overlay.size_percent': getValue('flag_overlay.size_percent'),
        'flag_overlay.position': getValue('flag_overlay.position'),
        'flag_overlay.opacity_percent': getValue('flag_overlay.opacity_percent'),
        'flag_overlay.duration_seconds': getValue('flag_overlay.duration_seconds'),
        'flag_overlay.en_image': flagAssets.en,
        'flag_overlay.fr_image': flagAssets.fr,
        // Retain history capacity, expanding only for a higher switch count.
        'detection.buffer_size': Math.max(Number(getValue('detection.buffer_size')), Number(getValue('detection.switch_threshold'))),
        'detection.switch_threshold': getValue('detection.switch_threshold'),
        'detection.min_word_length': getValue('detection.min_word_length'),
        'detection.model_confidence_threshold': getValue('detection.model_confidence_threshold'),
        'detection.fallback_to_buffer_on_ambiguous': getValue('detection.fallback_to_buffer_on_ambiguous'),
        'frustration.enabled': getValue('frustration.enabled'),
    }};
}}
updateFlagControls(false);
renderFlagAsset('en');
renderFlagAsset('fr');
</script>
</body>
</html>
"""

    @objc.python_method
    def set_flag_enabled(self, enabled):
        """Mirror a menu toggle without replacing unsaved form values."""
        enabled = bool(enabled)
        self.config.flag_overlay.enabled = enabled
        self._pending_flag_enabled = enabled
        if not enabled:
            self.stop_flag_preview()
        if self._webview_loaded:
            self._apply_pending_flag_enabled()

    @objc.python_method
    def _apply_pending_flag_enabled(self):
        enabled = self._pending_flag_enabled
        if enabled is None:
            return
        script = (
            "document.getElementById('flag_overlay.enabled').checked = "
            + json.dumps(enabled)
            + "; updateFlagControls(false);"
        )
        self.webview.evaluateJavaScript_completionHandler_(script, None)
        self._pending_flag_enabled = None

    def webView_didFinishNavigation_(self, _webview, _navigation):
        self._webview_loaded = True
        self._apply_pending_flag_enabled()
        self._sync_flag_preview_link()

    @objc.python_method
    def is_flag_preview_active(self):
        return self._flag_preview_active and self._window_open and not self._saving

    @objc.python_method
    def _sync_flag_preview_link(self):
        if self._webview_loaded:
            script = f"setFlagPreviewState({json.dumps(self._flag_preview_active)}, {self._preview_session}, {json.dumps(self._flag_preview_language)})"
            try:
                self.webview.evaluateJavaScript_completionHandler_(script, None)
            except Exception:
                # Closing a stale WebView must not prevent preview cleanup.
                logging.exception("Could not refresh the flag preview link")

    @objc.python_method
    def _hide_flag_preview(self):
        was_active = self._flag_preview_active
        self._flag_preview_active = False
        self._flag_preview_language = None
        if was_active and self.on_flag_preview is not None:
            try:
                self.on_flag_preview(None)
            except Exception:
                logging.exception("Could not close the flag preview")
        self._sync_flag_preview_link()

    @objc.python_method
    def stop_flag_preview(self):
        """Stop preview and invalidate bridge messages queued before this stop."""
        self._preview_session += 1
        self._hide_flag_preview()

    @objc.python_method
    def _set_asset_busy(self, lang, busy):
        if busy:
            self._asset_busy.add(lang)
        else:
            self._asset_busy.discard(lang)
        self._save_button.setEnabled_(not self._asset_busy and not self._saving)
        self.webview.evaluateJavaScript_completionHandler_(
            f"setFlagAssetBusy({json.dumps(lang)}, {json.dumps(busy)})", None)

    @objc.python_method
    def _set_flag_asset(self, lang, identifier, thumbnail):
        self._flag_assets[lang] = identifier
        self._asset_thumbnails[lang] = thumbnail
        self.webview.evaluateJavaScript_completionHandler_(
            f"setFlagAsset({json.dumps(lang)}, {json.dumps(identifier)}, {json.dumps(thumbnail)})", None)

    @objc.python_method
    def _start_flag_import(self, lang, method, source):
        if not self._window_open or self._saving:
            return
        self._asset_generation[lang] += 1
        generation, session = self._asset_generation[lang], self._asset_session
        self._set_asset_busy(lang, True)
        if self._asset_executor is None:
            self._asset_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix='flag-import')
        try:
            future = self._asset_executor.submit(getattr(self._flag_asset_store, method), source)
            future.add_done_callback(lambda result: AppHelper.callAfter(
                self._finish_flag_import, lang, generation, session, result))
        except Exception:
            self._set_asset_busy(lang, False)
            self._flag_import_error("The image import could not start. Please try again.")

    @objc.python_method
    def _finish_flag_import(self, lang, generation, session, future):
        if (not self._window_open or self._saving or session != self._asset_session
                or generation != self._asset_generation[lang]):
            return
        self._set_asset_busy(lang, False)
        try:
            asset = future.result()
            self._set_flag_asset(lang, asset.asset_id, asset.thumbnail)
        except Exception as error:
            self._flag_import_error(str(error) if isinstance(error, ValueError)
                                    else "The image could not be imported. Please try another file or URL.")

    @objc.python_method
    def _flag_import_error(self, message):
        alert = NSAlert.alloc().init()
        alert.setMessageText_("Flag image could not be imported")
        alert.setInformativeText_(message)
        alert.runModal()

    @objc.python_method
    def _choose_flag_file(self, lang):
        self.stop_flag_preview()
        panel = NSOpenPanel.openPanel()
        panel.setCanChooseFiles_(True)
        panel.setCanChooseDirectories_(False)
        panel.setAllowsMultipleSelection_(False)
        panel.setAllowedFileTypes_(['png', 'jpg', 'jpeg', 'gif'])
        session = self._asset_session
        def selected(result):
            if result == NSModalResponseOK and self._window_open and session == self._asset_session:
                self._start_flag_import(lang, 'import_file', str(panel.URL().path()))
        panel.beginSheetModalForWindow_completionHandler_(self.win, selected)

    @objc.python_method
    def _choose_flag_url(self, lang):
        self.stop_flag_preview()
        prompt = NSAlert.alloc().init()
        prompt.setMessageText_("Import Flag from URL")
        prompt.setInformativeText_("Enter a direct link to a PNG, JPG, or GIF image.")
        field = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 400, 24))
        field.setPlaceholderString_("https://example.com/flag.png")
        prompt.setAccessoryView_(field)
        prompt.addButtonWithTitle_("Import")
        prompt.addButtonWithTitle_("Cancel")
        if prompt.runModal() == NSAlertFirstButtonReturn and self._window_open:
            self._start_flag_import(lang, 'import_url', str(field.stringValue()).strip())

    @objc.python_method
    def _close_asset_imports(self):
        self._asset_session += 1
        if self._asset_executor is not None:
            self._asset_executor.shutdown(wait=False, cancel_futures=True)
            self._asset_executor = None

    @objc.python_method
    def _close_eligible_keys(self):
        popover = getattr(self, '_eligible_keys_popover', None)
        if popover is not None:
            popover.performClose_(None)
            self._eligible_keys_popover = None

    @objc.python_method
    def _show_eligible_keys(self, anchor):
        if self._eligible_keys_popover is not None and self._eligible_keys_popover.isShown():
            self._close_eligible_keys()
            return
        try:
            x, y, width, height = (float(anchor.get(key, default)) for key, default in
                                   (('x', 0), ('y', 0), ('width', 180), ('height', 18)))
            if not all(math.isfinite(value) for value in (x, y, width, height)):
                return
            groups = eligible_key_pairs(self.config.language.layouts)
            self._eligible_keys_popover = make_key_popover(groups)
            flipped = self.webview.isFlipped()
            native_y = y if flipped else self.webview.bounds().size.height - y - height
            rect = NSMakeRect(x, native_y, max(1, width), max(1, height))
            self._eligible_keys_popover.showRelativeToRect_ofView_preferredEdge_(
                rect, self.webview, NSMaxYEdge if flipped else NSMinYEdge)
        except Exception:
            logging.exception("Could not show eligible special keys")
            self._close_eligible_keys()
            alert = NSAlert.alloc().init()
            alert.setMessageText_("Special key list unavailable")
            alert.setInformativeText_("Enable the U.S. and Canadian–CSA keyboard layouts, then try again.")
            alert.runModal()

    @objc.python_method
    def handle_save(self, data):
        """Handle live preview messages without changing or saving config."""
        if not self._window_open or self._saving:
            return
        try:
            data = dict(data)
            if data.get('session', self._preview_session) != self._preview_session:
                return
            action = data.get('action')
            if action == 'show_eligible_keys':
                self._show_eligible_keys(dict(data.get('anchor') or {}))
                return
            if action == 'settings_pane_changed':
                pane = data.get('pane')
                if pane in ('general', 'advanced'):
                    self._close_eligible_keys()
                    self._selected_pane = pane
                return
            if action in ('choose_flag_file', 'choose_flag_url', 'reset_flag_asset'):
                lang = data.get('lang')
                if lang not in ('en', 'fr') or lang in self._asset_busy:
                    return
                if action == 'choose_flag_file':
                    self._choose_flag_file(lang)
                elif action == 'choose_flag_url':
                    self._choose_flag_url(lang)
                else:
                    self._asset_generation[lang] += 1
                    self._set_flag_asset(lang, '', '')
                return
            if action == 'open_debug_log':
                callback = getattr(self, 'on_open_log', None)
                if callback is not None:
                    callback()
                return
            if action == 'flag_preview_toggle':
                active = data.get('active', not self._flag_preview_active)
                if not active:
                    self.stop_flag_preview()
                    return
            elif action == 'flag_preview_update':
                if not self._flag_preview_active:
                    return
            else:
                return
            language = data.get('language', getattr(self, '_flag_preview_language', None))
            if language is not None and language not in ('en', 'fr'):
                return
            self._flag_preview_language = language
            if self.on_flag_preview is None:
                self._sync_flag_preview_link()
                return
            values = dict(data.get('values') or {})
            flag_values = {
                key: values[key] for key in (
                    'flag_overlay.enabled', 'flag_overlay.size_percent',
                    'flag_overlay.position', 'flag_overlay.opacity_percent',
                )
            }
            for lang in ('en', 'fr'):
                key = f'flag_overlay.{lang}_image'
                flag_values[key] = values.get(key, getattr(self.config.flag_overlay, f'{lang}_image', ''))
            flag_values['flag_overlay.duration_seconds'] = values.get(
                'flag_overlay.duration_seconds', getattr(self.config.flag_overlay, 'duration_seconds', 0.5))
            if language is not None:
                flag_values['preview_language'] = language
            if not flag_values['flag_overlay.enabled']:
                self.stop_flag_preview()
                return
            # The app's ownership guard checks this before displaying a preview.
            self._flag_preview_active = True
            self.on_flag_preview(flag_values)
        except Exception:
            logging.exception("Could not update the flag preview")
            self.stop_flag_preview()
    
    def save_(self, _):
        """Save settings"""
        if not self._window_open or self._saving or self._asset_busy:
            return
        self._saving = True
        self._close_eligible_keys()
        self.stop_flag_preview()
        # Get values from HTML form via JavaScript
        script = "JSON.stringify(getFormValues())"
        try:
            self.webview.evaluateJavaScript_completionHandler_(script, self.process_save)
        except Exception as exc:
            self.process_save(None, exc)
    
    def process_save(self, result, error):
        """Process the form values from JavaScript"""
        if not self._window_open:
            self._saving = False
            return
        try:
            if error:
                raise ValueError("Could not read the settings form")
            values = json.loads(result)
            if self.on_save is None:
                raise RuntimeError("Settings callback is not available")
            self.on_save(values)
            self._close_asset_imports()
            self._window_open = False
            self.win.orderOut_(None)
        except Exception as exc:
            # Keep the form open and retain the previous live settings on failure.
            alert = NSAlert.alloc().init()
            alert.setMessageText_("Settings could not be saved")
            alert.setInformativeText_(str(exc))
            alert.runModal()
        finally:
            self._saving = False

    def cancel_(self, _):
        """Close without saving"""
        self._close_eligible_keys()
        self._window_open = False
        self._close_asset_imports()
        self.stop_flag_preview()
        self.win.orderOut_(None)

    def windowWillClose_(self, _notification):
        self._close_eligible_keys()
        self._window_open = False
        self._close_asset_imports()
        self.stop_flag_preview()
    
    def show(self):
        """Show window (non-modal)"""
        self._close_eligible_keys()
        self._window_open = True
        self._saving = False
        self._selected_pane = 'general'
        if self._webview_loaded:
            self.webview.evaluateJavaScript_completionHandler_("showPane('general', false)", None)
        NSRunningApplication.currentApplication().activateWithOptions_(
            NSApplicationActivateIgnoringOtherApps
        )
        self.win.makeKeyAndOrderFront_(None)
