# Toast

A short message that appears in the corner after something finishes or fails in the background, then gets out of the way.

**Setup.** Wrap the app once in `ToastProvider` (outside `AppShell`). Anywhere inside, call `useToast().show({...})`; it returns an id you can pass to `dismiss`. Reusing an `id` replaces that toast, which suits progress ("Updating 1 of 3 hosts…" → "Updated 3 hosts").

**When to use which**
- **Toast:** the result of an action the person started that finished out of view, or a background event they should know about now. "Restarted `jellyfin` on `nas-01`".
- **Alert:** a condition that stays true on the page (a host is running hot). It stays until the cause is fixed.
- **NotificationList:** the history. Every warning and danger toast should also land there, so nothing is lost when a toast closes.
- Nothing at all for actions whose result is already visible where the person is looking (a Switch flipping).

**Writing.** The title says what happened and where, in the past tense. The optional description says why or what's next. One `action` at most ("View logs", "Retry", "Undo"); never put the only way to do something in a toast.

**Timing.** Info and success close after 5 seconds; warning and danger stay until dismissed. Hovering or focusing the stack pauses the countdown. At most three show at once; the oldest goes first.

**Accessibility.** Toasts never take focus. Each is announced through a live region (danger interrupts, the rest wait their turn), and the stack is a labelled "Notifications" region that keyboard and screen-reader users can reach. Toasts float over content with `shadow-float`, the only shadow in the system.
