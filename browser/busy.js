/**
 * True if discarding this frame would destroy something. It is serialised into the page, so it must not
 * use anything outside its own body. Without guard.js (tab opened before access was given) only
 * what the page shows can be seen: changed form fields, live video or audio, window.onbeforeunload.
 */
export function busy() {
  // A throw would look like a frame that cannot run scripts, so say busy instead.
  try {
    const state = window[Symbol.for('browser-lean')];
    const changed = (field) => {
      if (['hidden', 'submit', 'button', 'reset', 'image', 'search'].includes(field.type)) return false;
      if (field.type === 'checkbox' || field.type === 'radio') return field.checked !== field.defaultChecked;
      if (field.type === 'file') return field.files.length > 0;
      if (field.options) {
        const options = [...field.options];
        if (options.some((o) => o.defaultSelected)) return options.some((o) => o.selected !== o.defaultSelected);
        return field.selectedIndex > (field.multiple ? -1 : 0);
      }
      return field.value !== field.defaultValue;
    };
    // Frameworks copy typed text into defaultValue, so also look at what the user typed into.
    const filled = (field) => {
      if (!field.isConnected) return false;
      if (field.isContentEditable) return field.textContent.trim() !== '';
      if (field.type === 'checkbox' || field.type === 'radio') return changed(field);
      return Boolean(field.value);
    };
    return Boolean(
      window.onbeforeunload
      // With guard.js the user's own input is known; fields changed by the page's scripts are not work.
      || (!state && [...document.querySelectorAll('input, textarea, select')].some(changed))
      || [...document.querySelectorAll('video, audio')].some((media) => media.srcObject?.active)
      || (state && (state.uploads > 0
        // Many sites listen only to log the visit. An added listener can block leaving only through these.
        // shortcut: a listener that hands the event to another function is missed; typed text is still caught.
        || [...state.unload].some((listener) => /preventDefault|returnValue/.test(String(listener.handleEvent || listener)))
        || [...state.typed].some(filled)
        || [...state.tracks].some((track) => track.readyState === 'live')
        || [...state.peers].some((p) => ['connecting', 'connected', 'disconnected'].includes(p.connectionState)))),
    );
  } catch {
    return true;
  }
}
