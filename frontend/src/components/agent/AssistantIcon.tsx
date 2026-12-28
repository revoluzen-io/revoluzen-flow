/** The Flow Assistant's icon. Every place that shows the assistant uses this
 *  one, so people see it is the same assistant on every page. */
export default function AssistantIcon({ size = 16 }: { size?: number }) {
  return (
    <svg
      data-testid="assistant-icon"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z" />
    </svg>
  );
}

/** The icon on its round badge, for a panel header or next to a reply. */
export function AssistantAvatar({ size = 28 }: { size?: number }) {
  return (
    <div
      className="shrink-0 rounded-full bg-gradient-to-br from-indigo-500 to-purple-600 flex items-center justify-center text-white shadow-sm"
      style={{ width: size, height: size }}
    >
      <AssistantIcon size={Math.round(size * 0.55)} />
    </div>
  );
}
