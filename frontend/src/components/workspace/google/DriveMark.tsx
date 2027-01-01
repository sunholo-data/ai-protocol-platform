// A small Google Drive mark: on a document from Drive, and on the sidebar's
// "Google Drive" folder. With a `label` it is an image that says what it means;
// without one it is decoration beside words that already say it.

export function DriveMark({ label, className = "h-3.5 w-3.5" }: { label?: string; className?: string }) {
  return (
    <svg
      viewBox="0 0 24 22"
      className={`shrink-0 ${className}`}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      data-testid="drive-mark"
    >
      {label ? <title>{label}</title> : null}
      <path d="M8 1h8l8 13.5h-8z" fill="#f4b400" />
      <path d="M8 1 0 14.5 4 21.5l8-13.6z" fill="#0f9d58" />
      <path d="M4 21.5h16l4-7H8z" fill="#4285f4" />
    </svg>
  );
}
