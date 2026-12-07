/** What a password manager's generator must meet (Safari reads `passwordrules`; others read
 * `minlength`, which the field gets too). Spread onto a new-password Input. */
export function passwordRules(min: number): Record<string, string> {
  return { passwordrules: `minlength: ${min};` }
}
