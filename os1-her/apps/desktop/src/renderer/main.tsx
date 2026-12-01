import { App, type MaveConfig, type Os1Config } from "@mave/ui";
import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

declare global {
  interface Window {
    mave?: {
      config?: MaveConfig;
      getConfig?: () => Promise<MaveConfig>;
    };
    os1?: {
      config?: Os1Config;
      getConfig?: () => Promise<Os1Config>;
    };
  }
}

const FALLBACK_CONFIG: MaveConfig = {
  orchestratorUrl:
    typeof window !== "undefined" && window.location.origin && !window.location.origin.startsWith("file://")
      ? window.location.origin
      : "http://127.0.0.1:9000",
};

function Root() {
  const [config, setConfig] = useState<MaveConfig | null>(
    () => window.mave?.config ?? window.os1?.config ?? (window.mave?.getConfig || window.os1?.getConfig ? null : FALLBACK_CONFIG)
  );

  useEffect(() => {
    const getCfg = window.mave?.getConfig || window.os1?.getConfig;
    if (config || !getCfg) return;
    let alive = true;
    void getCfg()
      .then((c) => {
        if (alive) setConfig(c);
      })
      .catch(() => {
        if (alive) setConfig(FALLBACK_CONFIG);
      });
    return () => {
      alive = false;
    };
  }, [config]);

  if (!config) return null;
  return <App config={config} />;
}

// biome-ignore lint/style/noNonNullAssertion: root exists in index.html
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Root />
  </StrictMode>,
);
