/** The cookie that remembers a collapsed sidebar ("collapsed" / "open"). A cookie and not
 *  localStorage, so the server already renders the page at the right width (no jump when the page
 *  loads). Not a secret. It lives here, in a file without "use client": the server layout reads it. */
export const SIDEBAR_COOKIE = "sidebar";
