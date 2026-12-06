// The shell: header and the three panels. It holds no feature state; the features talk to
// each other only through the event bus (src/shared/events.tsx).
import { config } from "./config";
import { ChatPanel } from "./features/assistant";
import { LibraryPanel } from "./features/library";
import { PdfViewer } from "./features/viewer";
import { EventBusProvider } from "./shared/events";
import { HealthBadge } from "./shared/ui/HealthBadge";

export function App() {
  return (
    <EventBusProvider>
      <div className="app">
        <header className="app-header">
          <h1>{config.appTitle}</h1>
          <HealthBadge />
        </header>
        <main className="app-main">
          <aside className="pane pane-library">
            <LibraryPanel />
          </aside>
          <div className="pane pane-chat">
            <ChatPanel />
          </div>
          <div className="pane pane-viewer">
            <PdfViewer />
          </div>
        </main>
      </div>
    </EventBusProvider>
  );
}
