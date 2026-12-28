/** What to tell someone when the server refuses a page because its line order is broken. */
export function damagedPageMessage(page: number): string {
  return `Page ${page} is damaged and can't be loaded. See Broken Line Order in the script help.`;
}
