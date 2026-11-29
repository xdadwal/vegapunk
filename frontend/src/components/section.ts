/** A part of a page that holds settings and is saved by the page's one Save button. */
export type SectionHandle = {
  /** Save what was changed. Resolves to whether it worked; the section shows its own error. */
  save: () => Promise<boolean>
}
