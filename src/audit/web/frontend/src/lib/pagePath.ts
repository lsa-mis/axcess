/**
 * A page's address without the site, which the report already names. The part
 * after "#" stays: a single-page app's pages differ only there ("/#/about",
 * "/#/projects"), and without it every page read "/". A page on another host
 * (a subdomain) keeps its host.
 *
 * For a short list that has to say which page. Not the page's title: many sites
 * give all their pages the same one.
 */
export function pagePath(url: string, seedUrl: string): string {
  try {
    const parsed = new URL(url);
    const path = `${parsed.pathname}${parsed.search}${parsed.hash}` || "/";
    return parsed.host === new URL(seedUrl).host ? path : `${parsed.host}${path}`;
  } catch {
    return url;
  }
}
