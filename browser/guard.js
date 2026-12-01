// Runs inside web pages, only with site access, before their own scripts. It notes work that a
// discard would destroy and that the page cannot be asked about later. busy.js reads the notes.
// Nothing leaves the page. A page can only mislead about itself.
(() => {
  const key = Symbol.for('browser-lean');
  if (window[key]) return;
  const state = { typed: new Set(), peers: new Set(), tracks: new Set(), unload: new Set(), uploads: 0 };
  Object.defineProperty(window, key, { value: state });

  addEventListener('input', (event) => {
    const field = event.composedPath()[0];
    if (event.isTrusted && field.type !== 'search') state.typed.add(field);
  }, true);

  if (window.RTCPeerConnection) {
    window.RTCPeerConnection = new Proxy(window.RTCPeerConnection, {
      construct(target, args, newTarget) {
        const peer = Reflect.construct(target, args, newTarget);
        state.peers.add(peer);
        return peer;
      },
    });
    if (window.webkitRTCPeerConnection) window.webkitRTCPeerConnection = window.RTCPeerConnection;
  }

  const wrap = (object, name, around) => {
    const original = object?.[name];
    if (original) object[name] = function (...args) { return around.call(this, original, args); };
  };

  for (const name of ['getUserMedia', 'getDisplayMedia']) {
    wrap(window.MediaDevices?.prototype, name, function (original, args) {
      return original.apply(this, args).then((stream) => {
        for (const track of stream.getTracks()) state.tracks.add(track);
        return stream;
      });
    });
  }

  // Files and binary data only: a text body may be a long poll that never ends.
  const upload = (body) => [Blob, FormData, ArrayBuffer, ReadableStream].some((type) => body instanceof type)
    || ArrayBuffer.isView(body);
  const done = () => { state.uploads -= 1; };

  wrap(XMLHttpRequest.prototype, 'send', function (original, args) {
    original.apply(this, args);
    if (upload(args[0]) && this.readyState !== 4) {
      state.uploads += 1;
      this.addEventListener('loadend', done, { once: true });
    }
  });
  wrap(window, 'fetch', function (original, args) {
    const result = original.apply(this, args);
    if (upload(args[1]?.body)) {
      state.uploads += 1;
      result.then(done, done);
    }
    return result;
  });

  wrap(window, 'addEventListener', function (original, args) {
    if (args[0] === 'beforeunload' && args[1]) state.unload.add(args[1]);
    return original.apply(this, args);
  });
  wrap(window, 'removeEventListener', function (original, args) {
    if (args[0] === 'beforeunload') state.unload.delete(args[1]);
    return original.apply(this, args);
  });
})();
