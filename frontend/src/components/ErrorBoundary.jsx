import { Component } from 'react'

/* What is shown when a screen breaks while it is being drawn.
 *
 * Without this, one value of the wrong shape anywhere on a page leaves the
 * whole app blank, and a health worker looking at a blank page has no way to
 * tell a broken screen from a dead phone. Here she is told plainly, and the
 * two things that get her going again are one tap away. Nothing she had
 * queued is lost by either: the outbox is on the device, not in the page.
 */
export default class ErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { broken: false }
  }

  static getDerivedStateFromError() {
    return { broken: true }
  }

  componentDidCatch(error) {
    // For whoever opens the console afterwards. Nothing is sent anywhere.
    console.error('A screen failed to draw:', error)
  }

  componentDidUpdate(before) {
    // Going to another screen is a fresh start.
    if (this.state.broken && before.at !== this.props.at) this.setState({ broken: false })
  }

  render() {
    if (!this.state.broken) return this.props.children
    return (
      <div className="notice bad" role="alert" style={{ margin: '24px auto', maxWidth: 560 }}>
        <strong>This screen could not be shown</strong>
        <div className="tiny mt-1">
          Something on it was not what the app expected. Nothing you saved is lost.
        </div>
        <div className="row mt-2" style={{ gap: 8 }}>
          <button type="button" className="small" onClick={() => window.location.reload()}>
            Reload
          </button>
          <button type="button" className="quiet small" onClick={() => { window.location.href = '/' }}>
            Go to the dashboard
          </button>
        </div>
      </div>
    )
  }
}
