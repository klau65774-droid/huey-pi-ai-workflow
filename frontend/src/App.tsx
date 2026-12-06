import { useEffect, useEffectEvent, useState } from "react";
import { api, ApiClientError, isAbortError } from "./api/client";
import { BenchmarksTab } from "./components/BenchmarksTab";
import { HeaderNav, type ConsoleTabId } from "./components/HeaderNav";
import { Pi4BResourceLabTab } from "./components/Pi4BResourceLabTab";
import { SecurityRedactTab } from "./components/SecurityRedactTab";
import { WorkflowInspectorTab } from "./components/WorkflowInspectorTab";
import { useLatestRequest } from "./hooks/useLatestRequest";
import { useTheme } from "./hooks/useTheme";
import type { BenchmarksResponse, MetaResponse, PresetSummary } from "./types/api";

export function App() {
  const { resolved: resolvedTheme, toggle: toggleTheme } = useTheme();
  const [activeTab, setActiveTab] = useState<ConsoleTabId>("inspector");

  const [meta, setMeta] = useState<MetaResponse | null>(null);
  const [presets, setPresets] = useState<PresetSummary[]>([]);
  const [bootError, setBootError] = useState<string | null>(null);

  const [benchmarks, setBenchmarks] = useState<BenchmarksResponse | null>(null);
  const bench = useLatestRequest(activeTab === "benchmarks");

  useEffect(() => {
    const ctrl = new AbortController();
    const onError = (err: unknown) => {
      if (ctrl.signal.aborted || isAbortError(err)) return;
      setBootError(err instanceof ApiClientError ? err.message : "Unable to reach Pi 4B backend.");
    };
    void api.getMeta(ctrl.signal).then((response) => {
      if (!ctrl.signal.aborted) setMeta(response);
    }).catch(onError);
    void api.getPresets(ctrl.signal).then((response) => {
      if (!ctrl.signal.aborted) setPresets(response.presets);
    }).catch(onError);
    return () => ctrl.abort();
  }, []);

  const fetchBenchmarks = () => bench.run(api.getBenchmarks, setBenchmarks, "Failed to load benchmarks.");
  const onBenchEntry = useEffectEvent(() => {
    if (!benchmarks) void fetchBenchmarks();
  });
  useEffect(() => {
    if (activeTab === "benchmarks") onBenchEntry();
  }, [activeTab]);

  return (
    <div className="app-shell">
      <HeaderNav
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        resolvedTheme={resolvedTheme}
        onToggleTheme={toggleTheme}
      />

      <main className="main-content">
        {bootError && (
          <div className="inline-banner" role="alert" style={{ marginBottom: 14 }}>
            <span>{bootError}</span>
          </div>
        )}

        <div
          role="tabpanel"
          aria-labelledby="tab-inspector"
          hidden={activeTab !== "inspector"}
        >
          <WorkflowInspectorTab active={activeTab === "inspector"} meta={meta} presets={presets} />
        </div>

        <div role="tabpanel" aria-labelledby="tab-lab" hidden={activeTab !== "lab"}>
          <Pi4BResourceLabTab active={activeTab === "lab"} meta={meta} />
        </div>

        <div role="tabpanel" aria-labelledby="tab-security" hidden={activeTab !== "security"}>
          <SecurityRedactTab active={activeTab === "security"} />
        </div>

        <div role="tabpanel" aria-labelledby="tab-benchmarks" hidden={activeTab !== "benchmarks"}>
          <BenchmarksTab
            data={benchmarks}
            loading={bench.loading}
            error={bench.error}
            onRefresh={() => void fetchBenchmarks()}
          />
        </div>
      </main>
    </div>
  );
}

export default App;
