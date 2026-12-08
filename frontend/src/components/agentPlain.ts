/**
 * Agent-written text with its inline Markdown markers taken out (`**bold**` and `code`, as
 * `AgentText` reads them), for places that take plain text: tooltips, aria labels, dialog and
 * toast titles, search. Stray markers that `AgentText` would show as text are kept.
 */
export function plainAgentText(text: string): string {
  return text.replace(/\*\*([^*\n]+?)\*\*/g, '$1').replace(/`([^`\n]+)`/g, '$1')
}
