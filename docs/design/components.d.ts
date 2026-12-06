import type * as React from 'react';

export type Status = 'online' | 'degraded' | 'offline' | 'unknown';

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  /** primary: the one main action per view · secondary: default · ghost: low-emphasis, toolbars · quiet: ink-muted until hover, for secondary header links · danger: destructive */
  variant?: 'primary' | 'secondary' | 'ghost' | 'quiet' | 'danger';
  /** md (36px) by default; sm (28px) inside cards and rows; both grow to 44px on touch screens */
  size?: 'md' | 'sm';
  /** Shows a spinner (replacing a leading Icon), disables the button and sets aria-busy. Change the label too: "Restarting…" */
  loading?: boolean;
}
export declare function Button(props: ButtonProps): React.ReactElement;

export interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
  /** Visible label; always provide one */
  label?: string;
  /** Helper text under the field */
  hint?: string;
  /** Error message; replaces the hint and marks the field invalid */
  error?: string;
  /** Monospace text, for hostnames, IPs, paths and commands */
  mono?: boolean;
}
export declare function Input(props: InputProps): React.ReactElement;

export interface StatusBadgeProps {
  status?: Status;
  /** Overrides the default label ("Online", "Degraded", …) */
  children?: React.ReactNode;
  className?: string;
}
export declare function StatusBadge(props: StatusBadgeProps): React.ReactElement;

export interface HostCardProps {
  /** Hostname, shown in mono */
  name: string;
  /** IP or DNS address */
  address?: string;
  /** OS or platform, e.g. "Debian 12" */
  os?: string;
  status?: Status;
  /** CPU use 0–100; the bar turns accent at 75 and danger at 90 */
  cpu?: number;
  /** Memory use 0–100 */
  memory?: number;
  /** Number of containers on the host, shown as "12 containers" */
  containers?: number;
  /** @deprecated Old name for containers; still accepted, and shown as containers */
  services?: number;
  /** Relative time the agent last reported, e.g. "12s ago" */
  lastSeen?: string;
  /** Buttons for the card footer (size "sm") */
  actions?: React.ReactNode;
  /** Makes the whole card a link to the host's page (the hostname is the link text); the card lifts 2px on hover */
  href?: string;
  className?: string;
}
export declare function HostCard(props: HostCardProps): React.ReactElement;

export interface ServiceRowProps {
  /** Service or container name, shown in mono */
  name: string;
  /** Host the service runs on */
  host?: string;
  port?: number;
  status?: Status;
  /** Buttons for the row (size "sm", variant "ghost") */
  actions?: React.ReactNode;
  className?: string;
}
export declare function ServiceRow(props: ServiceRowProps): React.ReactElement;

export interface AlertProps {
  /** info: neutral notice · success: an action finished · warning: needs attention soon · danger: something failed */
  tone?: 'info' | 'success' | 'warning' | 'danger';
  title?: string;
  children?: React.ReactNode;
  /** One Button (size "sm") that resolves the alert */
  action?: React.ReactNode;
  /** Shows a dismiss control when given */
  onDismiss?: () => void;
  className?: string;
}
export declare function Alert(props: AlertProps): React.ReactElement;

export interface ConfirmDialogProps {
  open: boolean;
  /** A question naming the action and target: "Stop jellyfin on nas-01?" */
  title: string;
  /** What will happen and whether it can be undone */
  children?: React.ReactNode;
  /** Verb + target, e.g. "Stop jellyfin" */
  confirmLabel: string;
  cancelLabel?: string;
  /** danger (default) for destructive actions; primary for consequential but safe ones */
  tone?: 'danger' | 'primary';
  /** If set, the person must type this exact text (usually the hostname) before confirming */
  confirmText?: string;
  /** Disables the confirm button while the agent runs the action */
  busy?: boolean;
  onConfirm: () => void;
  /** Called on Cancel, Escape and a click outside */
  onCancel: () => void;
}
export declare function ConfirmDialog(props: ConfirmDialogProps): React.ReactElement | null;

export interface SwitchProps {
  label: string;
  description?: string;
  /** Controlled state; omit and use defaultChecked for uncontrolled */
  checked?: boolean;
  defaultChecked?: boolean;
  disabled?: boolean;
  onChange?: (checked: boolean) => void;
  /** Options that belong to this switch, indented under it with a hairline and shown only while it is on */
  nested?: React.ReactNode;
  id?: string;
  className?: string;
}
export declare function Switch(props: SwitchProps): React.ReactElement;

/** A themed dropdown (select-only combobox with its own listbox, not a native <select>). */
export interface SelectProps extends Omit<React.HTMLAttributes<HTMLButtonElement>, 'onChange' | 'defaultValue'> {
  value?: string;
  defaultValue?: string;
  /** Called with an event-like object: e.target.value is the chosen value */
  onChange?: (e: { target: { value: string; name?: string; id: string }; currentTarget: { value: string; name?: string; id: string }; type: 'change' }) => void;
  name?: string;
  disabled?: boolean;
  required?: boolean;
  label?: string;
  hint?: string;
  error?: string;
  /** Strings, or {value, label, disabled}; or pass <option> children instead */
  options?: Array<string | { value: string; label: string; disabled?: boolean }>;
}
export declare function Select(props: SelectProps): React.ReactElement;

export interface TabItem {
  id: string;
  label: string;
  /** Optional count shown after the label */
  count?: number;
  /** Panel content; omit to render only the tab list (e.g. for routing) */
  content?: React.ReactNode;
}
export interface TabsProps {
  tabs: TabItem[];
  /** Accessible name for the tab list */
  label?: string;
  value?: string;
  defaultValue?: string;
  onChange?: (id: string) => void;
  id?: string;
  className?: string;
}
export declare function Tabs(props: TabsProps): React.ReactElement;

export interface LogLine {
  /** e.g. "14:02:11" */
  time?: string;
  level?: 'debug' | 'info' | 'warn' | 'error';
  text: string;
}
export interface LogViewProps {
  lines: Array<string | LogLine>;
  /** Header text, e.g. "journalctl -u jellyfin · nas-01" */
  title?: string;
  /** Small buttons in the header */
  toolbar?: React.ReactNode;
  /** Max height in px before scrolling (default 240) */
  height?: number;
  /** Keep scrolled to the newest line (default true) */
  follow?: boolean;
  emptyText?: string;
  className?: string;
}
export declare function LogView(props: LogViewProps): React.ReactElement;

export type IconName =
  | 'server' | 'hard-drive' | 'cpu' | 'memory-stick' | 'network' | 'router' | 'wifi' | 'monitor'
  | 'container' | 'box' | 'boxes' | 'database' | 'cloud' | 'globe'
  | 'terminal' | 'scroll-text' | 'activity' | 'gauge' | 'thermometer'
  | 'power' | 'play' | 'square' | 'rotate-cw' | 'refresh-cw' | 'download' | 'plus' | 'trash-2' | 'copy' | 'external-link' | 'search' | 'settings'
  | 'shield-check' | 'key-round' | 'lock' | 'bell'
  | 'check' | 'x' | 'info' | 'circle-alert' | 'triangle-alert' | 'chevron-down' | 'chevron-right' | 'chevron-left' | 'chevron-up' | 'menu' | 'arrow-up' | 'arrow-down' | 'bot' | 'send' | 'panel-right-close' | 'panel-right-open' | 'filter-x'
  | 'user' | 'history' | 'log-out' | 'clock';
export interface IconProps {
  name: IconName;
  /** px; 16 (default) beside 13–15px text, 20 in toolbars, 24 for empty states. Stroke is 1.75 at ≤16px, else 1.5 */
  size?: number;
  /** Color from a token; omit to inherit the text color */
  tone?: 'muted' | 'brand' | 'accent' | 'danger';
  /** Accessible name. Omit when the icon sits next to text that says the same (it is then hidden from screen readers) */
  label?: string;
  /** A lighter line for a quiet control, such as a panel's edge toggle (1.25) */
  strokeWidth?: number;
  className?: string;
}
export declare function Icon(props: IconProps): React.ReactElement | null;

export interface AppShellProps {
  /** The navigation, normally a <SideNav>. Shown as a 240px sidebar; below 768px it becomes a drawer behind a menu button */
  nav: React.ReactNode;
  /** Page content; rendered in a scrolling <main> */
  children?: React.ReactNode;
  /** Small icon buttons for the narrow-screen top bar (e.g. alerts) */
  barActions?: React.ReactNode;
  /** id for <main>, for a skip link (default "main") */
  mainId?: string;
  /** Fills the viewport (100dvh) by default; override height here when embedding */
  style?: React.CSSProperties;
  className?: string;
}
export declare function AppShell(props: AppShellProps): React.ReactElement;

export interface SideNavItem {
  id: string;
  label: string;
  icon?: IconName;
  /** Renders a link; without it the item is a button that calls onSelect */
  href?: string;
  /** Small number after the label, e.g. host count */
  count?: number;
  /** A status dot for items that are themselves a host or service */
  status?: Status;
}
export interface SideNavProps {
  sections: Array<{ label?: string; items: SideNavItem[] }>;
  /** id of the current page's item (gets aria-current="page") */
  value?: string;
  /** Called on click; inside AppShell the drawer then closes */
  onSelect?: (id: string, event: React.MouseEvent) => void;
  /** Replaces the default "Vegapunk" wordmark */
  brand?: React.ReactNode;
  /** The account menu pinned at the bottom (above footer): an AccountMenu element, or its props */
  account?: React.ReactNode | AccountMenuProps;
  /** Pinned to the very bottom, for fleet health; never for navigation (that goes in account) */
  footer?: React.ReactNode;
  /** Accessible name (default "Main") */
  label?: string;
  className?: string;
}
export declare function SideNav(props: SideNavProps): React.ReactElement;

export interface PageHeaderProps {
  title: string;
  /** Set the title in mono when it is a hostname or service name */
  mono?: boolean;
  /** Beside the title, e.g. a StatusBadge */
  meta?: React.ReactNode;
  description?: string;
  /** Path to this page; the last crumb is the current page */
  breadcrumbs?: Array<{ label: string; href?: string }>;
  /** Up to three Buttons, the primary one last */
  actions?: React.ReactNode;
  className?: string;
}
export declare function PageHeader(props: PageHeaderProps): React.ReactElement;

export interface EmptyStateProps {
  /** empty: nothing exists yet · no-results: a search or filter matched nothing · error: the data failed to load */
  kind?: 'empty' | 'no-results' | 'error';
  /** Defaults: box, search, circle-alert */
  icon?: IconName;
  /** What is (not) here, in plain words: "No hosts yet" */
  title: string;
  /** One or two sentences: why, and what to do next */
  children?: React.ReactNode;
  /** The one Button that fixes it (primary for empty, secondary otherwise) */
  action?: React.ReactNode;
  /** A ghost Button or link, e.g. "Read the setup guide" */
  secondaryAction?: React.ReactNode;
  /** Smaller, for inside a card, list or tab panel */
  compact?: boolean;
  /** Heading level for the title (default 2) */
  headingLevel?: 2 | 3 | 4;
  className?: string;
}
export declare function EmptyState(props: EmptyStateProps): React.ReactElement;

export interface SkeletonProps {
  /** text: paragraph lines · block: a chart or panel · host: HostCard shapes in a grid · service: ServiceRow shapes in a list */
  variant?: 'text' | 'block' | 'host' | 'service';
  /** How many cards, rows or blocks; match what usually loads (default 1) */
  count?: number;
  /** text only: number of lines (default 3) */
  lines?: number;
  width?: number | string;
  /** block only (default 96) */
  height?: number | string;
  className?: string;
}
export declare function Skeleton(props: SkeletonProps): React.ReactElement;

export interface SpinnerProps {
  /** px (default 16) */
  size?: number;
  /** Announced to screen readers; omit when nearby text already says what is loading */
  label?: string;
  className?: string;
}
export declare function Spinner(props: SpinnerProps): React.ReactElement;

export interface DataTableColumn<Row = any> {
  key: string;
  header: React.ReactNode;
  /** Cell content; defaults to row[key] */
  render?: (row: Row) => React.ReactNode;
  sortable?: boolean;
  /** Value to sort by when it differs from what is shown (e.g. a number behind "2h ago") */
  sortValue?: (row: Row) => string | number | null | undefined;
  /** First direction when this column is clicked (default "asc"; use "desc" for usage and time columns) */
  defaultDir?: 'asc' | 'desc';
  /** right for numbers */
  align?: 'left' | 'right';
  /** Mono for hostnames, IPs, ports, versions */
  mono?: boolean;
  width?: number | string;
}
export interface DataTableProps<Row = any> {
  columns: DataTableColumn<Row>[];
  rows: Row[];
  /** Property name or function giving a stable unique key (default "id") */
  rowKey?: string | ((row: Row) => string);
  /** Accessible name for the table, e.g. "Hosts" (rendered as a visually hidden caption) */
  caption: string;
  /** Text naming a row for its checkbox label ("Select nas-01"); defaults to the first column */
  rowLabel?: (row: Row) => string;
  /** The first column is a row header (th scope=row) unless false */
  rowHeaders?: boolean;
  sort?: { key: string; dir: 'asc' | 'desc' } | null;
  defaultSort?: { key: string; dir: 'asc' | 'desc' };
  onSortChange?: (sort: { key: string; dir: 'asc' | 'desc' }) => void;
  /** Rows arrive already sorted (server-side); the table only shows the sort state */
  manualSort?: boolean;
  selectable?: boolean;
  /** Selected row keys (controlled); omit to let the table manage selection */
  selected?: string[];
  /** Initially selected keys when uncontrolled */
  defaultSelected?: string[];
  onSelectionChange?: (keys: string[]) => void;
  /** Buttons shown in the bar while rows are selected; receives the selected keys */
  bulkActions?: (keys: string[]) => React.ReactNode;
  /** Shown in the bar when nothing is selected, e.g. a search Input */
  toolbar?: React.ReactNode;
  loading?: boolean;
  /** Skeleton rows while loading (default 5) */
  loadingRows?: number;
  /** Shown when rows is empty, normally an EmptyState (compact) */
  empty?: React.ReactNode;
  /** Scroll inside the table with a sticky header */
  maxHeight?: number | string;
  /** Makes each row open this URL: the first column's text becomes the link and the whole row is the click target */
  rowHref?: (row: Row) => string;
  /** Hides the selection bar's own Clear button (default false); use under a FilterBar, whose Reset clears the selection */
  hideClear?: boolean;
  className?: string;
}
export declare function DataTable<Row = any>(props: DataTableProps<Row>): React.ReactElement;

export type Tone = 'info' | 'success' | 'warning' | 'danger';
export interface ToastOptions {
  tone?: Tone;
  /** What happened and where: "Restarted jellyfin on nas-01" */
  title: string;
  description?: string;
  /** One follow-up, e.g. { label: 'View logs', onClick } or { label: 'Undo', onClick } */
  action?: { label: string; onClick: () => void };
  /** ms before it closes; default 5000 for info and success, null (stays until dismissed) for warning and danger */
  duration?: number | null;
  /** Reusing an id replaces that toast instead of adding another */
  id?: string;
  onDismiss?: () => void;
}
export interface ToastProps extends ToastOptions {
  /** Shows the close button; the provider passes this */
  onDismiss?: () => void;
  /** Stops the countdown (the provider pauses on hover and focus) */
  paused?: boolean;
  className?: string;
}
/** One toast as drawn; normally rendered for you by ToastProvider */
export declare function Toast(props: ToastProps): React.ReactElement;

export interface ToastProviderProps {
  children?: React.ReactNode;
  /** Most toasts on screen at once; the oldest goes first (default 3) */
  max?: number;
  /** bottom-right (default) or top on narrow layouts */
  position?: 'bottom' | 'top';
}
/** Wrap the app once, outside AppShell */
export declare function ToastProvider(props: ToastProviderProps): React.ReactElement;
/** Inside ToastProvider: show(options) returns an id; dismiss(id) closes it */
export declare function useToast(): { show: (options: ToastOptions) => string; dismiss: (id: string) => void };

export interface NotificationItem {
  id: string;
  tone?: Tone;
  title: string;
  body?: string;
  /** Host the event came from, shown in mono */
  host?: string;
  /** Relative time, e.g. "3 min ago" */
  time?: string;
  read?: boolean;
}
export interface NotificationListProps {
  items: NotificationItem[];
  /** Heading (default "Notifications") */
  title?: string;
  /** Makes each item a button, e.g. to open the host */
  onSelect?: (id: string) => void;
  /** Shows "Mark all read" while anything is unread */
  onMarkAllRead?: () => void;
  /** Replaces the default "No notifications" EmptyState */
  empty?: React.ReactNode;
  className?: string;
}
export declare function NotificationList(props: NotificationListProps): React.ReactElement;

/** Chart color slot 1–8 (tokens chart-1…chart-8). Keep a slot with its entity. */
export type ChartSlot = 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8;

export interface StatProps {
  /** Sentence case, no colon: "Hosts online" */
  label: string;
  /** Numbers are compacted (1,284 · 12.9K · 4.2M); pass a string to format yourself */
  value: number | string;
  /** Shown smaller after the value: "%", " GB" */
  unit?: string;
  /** Change vs a named period. good decides the color (brand / danger / muted), not the direction */
  delta?: { value: string; direction?: 'up' | 'down'; good?: boolean; period?: string };
  /** Recent values for a sparkline (about 12 points) */
  trend?: Array<number | null>;
  icon?: IconName;
  hint?: string;
  /** hero: the one headline number of a view (48px); at most one per view */
  size?: 'default' | 'hero';
  /** A smaller value (22px) whose delta stays on one line; for a fifth card in a row */
  compact?: boolean;
  className?: string;
}
export declare function Stat(props: StatProps): React.ReactElement;

export interface SparklineProps {
  values: Array<number | null>;
  /** Shown at the end of a dashed line when there are fewer than two values. Default "No data" */
  emptyTitle?: string;
  width?: number;
  height?: number;
  /** Color slot for the end dot (default 1) */
  slot?: ChartSlot;
  /** Accessible description; omit when the sparkline sits beside its number (it is then hidden) */
  label?: string;
  className?: string;
}
export declare function Sparkline(props: SparklineProps): React.ReactElement | null;

export interface TimeSeries {
  id?: string;
  /** Shown in the legend, end label, tooltip and table */
  name: string;
  /** Color slot; give each entity a fixed slot so filtering never repaints the others (default: position + 1) */
  slot?: ChartSlot;
  /** Every series shares the same timestamps; null = no data (the line breaks) */
  points: Array<{ t: number; v: number | null }>;
}
export interface TimeSeriesChartProps {
  series: TimeSeries[];
  /** No-data state: heading centred over the empty plot. Default "No data yet" */
  emptyTitle?: string;
  /** No-data state: one short line under emptyTitle */
  emptyText?: string;
  /** No-data state: start and end of the time range (ms), so the time labels still show */
  from?: number;
  to?: number;
  /** Names what is plotted; the only label a single series gets */
  title: string;
  description?: string;
  /** Plot height in px (default 200) */
  height?: number;
  /** Fix the top of the axis, e.g. 100 for percentages; default rounds the data max up to a clean number */
  yMax?: number;
  /** Appended by the default formatter: "%", " MB/s" */
  unit?: string;
  formatValue?: (v: number) => string;
  /** Default: 12-hour clock with AM/PM, e.g. "1:30 PM" */
  formatTime?: (t: number) => string;
  /** IANA time zone for the default formatter: the server's configured zone, e.g. "UTC" (default: the browser's) */
  timeZone?: string;
  className?: string;
}
export declare function TimeSeriesChart(props: TimeSeriesChartProps): React.ReactElement;

export interface BarListProps {
  items: Array<{ id?: string; label: string; value: number; display?: string }>;
  /** No-data state: heading centred over the empty rows. Default "No data yet" */
  emptyTitle?: string;
  emptyText?: string;
  /** No-data state: number of empty rows (default 4), or real row names to show with empty bars */
  emptyRows?: number;
  emptyLabels?: string[];
  title?: string;
  /** Labels in mono (service and host names) */
  mono?: boolean;
  /** Sorted largest first unless false */
  sort?: boolean;
  /** Full-scale value, e.g. a host's total memory; default the largest item */
  max?: number;
  unit?: string;
  formatValue?: (v: number) => string;
  /** One color for every bar (default slot 1) */
  slot?: ChartSlot;
  className?: string;
}
export declare function BarList(props: BarListProps): React.ReactElement;

export interface TextareaProps extends React.TextareaHTMLAttributes<HTMLTextAreaElement> {
  /** Always give one; set labelHidden when the context names the field (a chat composer) */
  label?: string;
  /** Keeps the label for screen readers but hides it on screen */
  labelHidden?: boolean;
  hint?: string;
  /** Replaces the hint and marks the field invalid */
  error?: string;
  /** Monospace text, for commands, config and log snippets */
  mono?: boolean;
  /** Starting height in lines (default 3; 1 for a chat composer) */
  rows?: number;
  /** Grows with its content up to this height in px, then scrolls (default 200) */
  maxHeight?: number;
  /** Enter calls onSubmit; Shift+Enter adds a new line. Ignored while an input method is composing */
  submitOnEnter?: boolean;
  onSubmit?: (value: string) => void;
}
export declare function Textarea(props: TextareaProps): React.ReactElement;

export interface ChatStep {
  id?: string;
  /** running: spinner · done: check (brand) · failed: x (danger) */
  status: 'running' | 'done' | 'failed';
  /** One line, past tense when done: "Read 15 min of logs from `home-assistant` on `pi-garage`". Backticks become mono */
  label: string;
}
export interface ChatMessageProps {
  role: 'user' | 'assistant';
  /** Plain text: blank lines split paragraphs, "- " lines become a list, "1. " a numbered list, `backticks` inline mono. Never parsed as HTML */
  text?: string;
  /** Extra content after the text, e.g. an ActionApproval */
  children?: React.ReactNode;
  /** Shown beside the name (assistant) or under the bubble (user): "2:02 PM" */
  time?: string;
  /** Assistant role only: the agent's name, e.g. "Atlas" (default "Agent") */
  name?: string;
  /** Assistant only: what it read or ran for this answer */
  steps?: ChatStep[];
  /** thinking: steps running, no text yet ("Thinking…") · streaming: text still arriving (a caret shows; screen readers wait for the end) */
  status?: 'thinking' | 'streaming' | 'done';
  thinkingLabel?: string;
  className?: string;
}
export declare function ChatMessage(props: ChatMessageProps): React.ReactElement;

export interface ChatThreadProps {
  /** ChatMessage elements, oldest first */
  children?: React.ReactNode;
  /** Accessible name for the log (default "Agent conversation") */
  label?: string;
  /** Keep scrolled to the newest message while the reader is at the bottom (default true) */
  follow?: boolean;
  /** Scroll inside the thread past this height */
  maxHeight?: number | string;
  /** Pinned under the thread: normally a Textarea with submitOnEnter and a Send button inside .vp-composer */
  composer?: React.ReactNode;
  className?: string;
}
export declare function ChatThread(props: ChatThreadProps): React.ReactElement;

export interface ActionApprovalProps {
  /** pending: asking (accent border) · running: the action is under way · done: success Alert · failed: danger Alert · dismissed: one plain line */
  state?: 'pending' | 'running' | 'done' | 'failed' | 'dismissed';
  /** A question naming action and target: "Restart home-assistant on pi-garage?" */
  title: React.ReactNode;
  /** What will happen: downtime, side effects */
  children?: React.ReactNode;
  /** Why it is asking: "pi-garage is set to Ask first" */
  reason?: React.ReactNode;
  /** The primary button names the action: "Restart home-assistant" */
  actionLabel: string;
  /** Shown on the loading button: "Restarting…" */
  runningLabel?: string;
  /** Default "Not now" */
  dismissLabel?: string;
  /** Use the danger button (stopping a container, anything with downtime) */
  destructive?: boolean;
  onApprove?: () => void;
  onDismiss?: () => void;
  /** done: the success Alert's title, e.g. "Restarted home-assistant on pi-garage" */
  result?: React.ReactNode;
  /** done: the evidence it worked, e.g. "It has answered health checks for 2 minutes." */
  resultDetail?: React.ReactNode;
  /** failed: what went wrong, as the danger Alert's title */
  error?: React.ReactNode;
  errorDetail?: React.ReactNode;
  /** dismissed: default "Not now. The finding stays open." */
  dismissedText?: React.ReactNode;
  className?: string;
}
export declare function ActionApproval(props: ActionApprovalProps): React.ReactElement;

export interface PaginationProps {
  /** Number of items in the list */
  total: number;
  /** Items per page */
  pageSize: number;
  /** Current page, 0-based (controlled). Clamped to the last page when total or pageSize shrinks */
  page?: number;
  /** Starting page when uncontrolled (default 0) */
  defaultPage?: number;
  /** Called with the new 0-based page, including when the page is clamped */
  onPageChange?: (page: number) => void;
  /** aria-label for the nav (default "Pages") */
  label?: string;
  /** Noun added for screen readers: "3–4 of 4 findings" */
  itemLabel?: string;
  className?: string;
}
export declare function Pagination(props: PaginationProps): React.ReactElement;

export interface FilterBarProps {
  /** The filter fields (Input, Select), laid out as a wrapping row aligned to their bottoms; stacks on phones */
  children?: React.ReactNode;
  /** Whether any search, filter or selection is set; Reset is disabled when false */
  active: boolean;
  /** Clear the search, every filter and the table's selection here; the consumer owns that state */
  onReset: () => void;
  className?: string;
}
/** The row of filters above a list or DataTable, ending in a Reset button (filter-x icon) */
export declare function FilterBar(props: FilterBarProps): React.ReactElement;

export interface AvatarProps {
  /** The letter shown; the first character is used, uppercased */
  initial?: string;
  /** Used for the initial when initial is omitted */
  name?: string;
  /** sm 16px (inline in menus) · md 28px (default) · lg 56px */
  size?: 'sm' | 'md' | 'lg';
  /** Accessible name. Omit when a name sits beside it (it is then hidden from screen readers, the default) */
  label?: string;
  className?: string;
}
export declare function Avatar(props: AvatarProps): React.ReactElement;

export interface AccountMenuItem {
  id: string;
  label: string;
  icon?: IconName;
  /** Renders a link; without it the item is a button that calls onSelect */
  href?: string;
}
export interface AccountMenuProps {
  /** Display name of the signed-in admin */
  name: string;
  /** Letter for the Avatar (default: the first letter of name) */
  initial?: string;
  /** Profile, Agents, Settings, Sign out */
  items: AccountMenuItem[];
  /** id of the current page; that item is marked like a SideNav item */
  value?: string;
  /** Open on first render (default: open when value is one of its items) */
  defaultOpen?: boolean;
  /** A line under the items, e.g. a fleet-health StatusBadge and the version */
  meta?: React.ReactNode;
  /** Called on click; inside AppShell the drawer then closes */
  onSelect?: (id: string, event: React.MouseEvent) => void;
  /** Accessible name for the item list (default "Account") */
  label?: string;
  id?: string;
  className?: string;
}
/** The signed-in admin at the bottom of the sidebar: a 44px button that opens Profile, Agents, Settings and Sign out above it. Escape closes it */
export declare function AccountMenu(props: AccountMenuProps): React.ReactElement;

export interface SliderProps {
  label: string;
  /** Controlled value; omit and use defaultValue for uncontrolled */
  value?: number;
  defaultValue?: number;
  onChange?: (value: number) => void;
  /** Default 0 */
  min?: number;
  /** Default 100 */
  max?: number;
  /** Default 1 */
  step?: number;
  /** Appended to the value, the min/max captions and aria-valuetext: "%", " GB" */
  unit?: string;
  hint?: string;
  disabled?: boolean;
  id?: string;
  className?: string;
}
export declare function Slider(props: SliderProps): React.ReactElement;

export interface DescriptionItem {
  term: string;
  value: React.ReactNode;
  /** Set the value in mono: hostnames, images, ports, paths */
  mono?: boolean;
  /** Makes the value a link */
  href?: string;
}
export interface DescriptionListProps {
  items: DescriptionItem[];
  className?: string;
}
/** Key/value facts in two columns; one column below 768px */
export declare function DescriptionList(props: DescriptionListProps): React.ReactElement;

export interface DetailsPanelItem {
  /** Sentence case: "Model", "Tokens in" */
  label: string;
  /** A missing value shows an em dash */
  value?: React.ReactNode;
  /** Values a machine prints: model names, hostnames */
  mono?: boolean;
}
export interface DetailsPanelMeter {
  label: string;
  value: number;
  max: number;
  /** The value as read aloud and shown: "18.2k of 64k tokens" */
  display: string;
  /** A threshold drawn on the track, such as where older messages are summarised */
  mark?: number;
  hint?: string;
}
export interface DetailsPanelSection {
  title: string;
  meter?: DetailsPanelMeter;
  items?: DetailsPanelItem[];
  /** One muted line under the rows */
  note?: React.ReactNode;
}
export interface DetailsPanelProps {
  /** Names the panel for screen readers too: "Chat details" */
  title?: string;
  sections: DetailsPanelSection[];
  /** Muted line at the bottom: what the numbers cover */
  footer?: React.ReactNode;
  /** Shows a close button */
  onClose?: () => void;
  className?: string;
  style?: React.CSSProperties;
}
/** Facts about the thing on screen, in a narrow column beside it: a chat's model, context and cost */
export declare function DetailsPanel(props: DetailsPanelProps): React.ReactElement;

export interface StepItem {
  label: string;
  detail?: string;
  state: 'done' | 'current' | 'upcoming';
}
export interface StepsProps {
  steps: StepItem[];
  /** Accessible name for the list, e.g. "Enroll a host" */
  label?: string;
  className?: string;
}
/** Numbered progress for setup and enrollment; the current step gets aria-current="step" */
export declare function Steps(props: StepsProps): React.ReactElement;

declare global {
  interface Window {
    Vegapunk: {
      Button: typeof Button;
      Input: typeof Input;
      StatusBadge: typeof StatusBadge;
      HostCard: typeof HostCard;
      ServiceRow: typeof ServiceRow;
      Alert: typeof Alert;
      ConfirmDialog: typeof ConfirmDialog;
      Switch: typeof Switch;
      Select: typeof Select;
      Tabs: typeof Tabs;
      LogView: typeof LogView;
      Icon: typeof Icon & { names: IconName[] };
      AppShell: typeof AppShell;
      SideNav: typeof SideNav;
      PageHeader: typeof PageHeader;
      EmptyState: typeof EmptyState;
      Skeleton: typeof Skeleton;
      Spinner: typeof Spinner;
      DataTable: typeof DataTable;
      Toast: typeof Toast;
      ToastProvider: typeof ToastProvider;
      useToast: typeof useToast;
      NotificationList: typeof NotificationList;
      Stat: typeof Stat;
      Sparkline: typeof Sparkline;
      TimeSeriesChart: typeof TimeSeriesChart;
      BarList: typeof BarList;
      Textarea: typeof Textarea;
      ChatThread: typeof ChatThread;
      ChatMessage: typeof ChatMessage;
      ActionApproval: typeof ActionApproval;
      Pagination: typeof Pagination;
      FilterBar: typeof FilterBar;
      AccountMenu: typeof AccountMenu;
      Avatar: typeof Avatar;
      Slider: typeof Slider;
      DescriptionList: typeof DescriptionList;
      Steps: typeof Steps;
      DetailsPanel: typeof DetailsPanel;
    };
  }
}
