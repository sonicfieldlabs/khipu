import { Component, type ReactNode } from "react";
import { approveDraftReplacement } from "./draftGuards";

export class ViewErrorBoundary extends Component<
  { view: string; resetKey: string; children: ReactNode },
  { failed: boolean; attempt: number }
> {
  state = { failed: false, attempt: 0 };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidUpdate(previous: Readonly<typeof this.props>) {
    if (this.state.failed && previous.resetKey !== this.props.resetKey)
      this.setState({ failed: false });
  }
  render() {
    if (this.state.failed)
      return (
        <main id="main">
          <h1>{this.props.view} could not open</h1>
          <p role="alert">
            The view failed to load or display. Retry it, or reload this page if
            a downloaded module is unavailable.
          </p>
          <button
            onClick={() => {
              const rollback = approveDraftReplacement("Retry this view");
              if (!rollback) return;
              this.setState(({ attempt }) => ({
                failed: false,
                attempt: attempt + 1,
              }));
            }}
          >
            Retry view
          </button>
          <button onClick={() => window.location.reload()}>Reload page</button>
        </main>
      );
    return <div key={this.state.attempt}>{this.props.children}</div>;
  }
}
