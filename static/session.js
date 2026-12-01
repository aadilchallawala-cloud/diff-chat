/* Launch fragments stay on the device. Reloads retain access in this tab. */
(() => {
  "use strict";
  const storageKey = "diff.launch-session";
  const supplied = new URLSearchParams(location.hash.slice(1)).get("token");
  let token = "";
  if (supplied) {
    history.replaceState(history.state, "", location.pathname + location.search);
    if (/^[\w-]{43}$/.test(supplied)) {
      token = supplied;
      try { sessionStorage.setItem(storageKey, token); } catch {}
    }
  } else {
    try { token = sessionStorage.getItem(storageKey) || ""; } catch {}
  }
  function localAPI(input) {
    const url = new URL(input, location.href);
    return url.origin === location.origin && url.pathname.startsWith("/api/") ? url : null;
  }
  const rawFetch = window.fetch.bind(window);
  window.fetch = (input, init = {}) => {
    if (!token || !localAPI(input instanceof Request ? input.url : input)) return rawFetch(input, init);
    const headers = new Headers(init.headers ?? (input instanceof Request ? input.headers : undefined));
    headers.set("Authorization", "Bearer " + token);
    return rawFetch(input, {...init, headers, redirect:"error"});
  };
  window.diffSession = Object.freeze({
    streamURL(path) {
      const url = localAPI(path);
      if (!url) throw Error("Stream must belong to this window.");
      url.searchParams.set("session", token);
      return url.href;
    },
    async download(path, filename) {
      if (!localAPI(path)) throw Error("Invalid download.");
      const response = await fetch(path);
      if (!response.ok) throw Error("Open diff again and retry the export.");
      const url = URL.createObjectURL(await response.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    }
  });
})();
