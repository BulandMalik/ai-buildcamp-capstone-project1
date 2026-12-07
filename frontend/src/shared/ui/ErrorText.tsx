/** An error a person can act on, with the ref (app_tid) to quote when reporting it. */
export function ErrorText({ message, appTid }: { message: string; appTid?: string }) {
  return (
    <p role="alert" className="error-text">
      {message}
      {appTid && <span className="error-ref"> (ref {appTid})</span>}
    </p>
  );
}
