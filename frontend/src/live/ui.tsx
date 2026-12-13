export function RequestStatus({ loading, error, reload, label }: {
  loading: boolean
  error?: string
  reload: () => void
  label: string
}) {
  if (loading) return <p className="empty-state" role="status">{label}</p>
  if (!error) return null
  return (
    <div className="empty-state">
      <p className="form-error" role="alert">{error}</p>
      <button className="button button-secondary button-small" onClick={reload}>Try again</button>
    </div>
  )
}
