import { contextBridge, ipcRenderer } from "electron";

const api = {
  getConfig: () => ipcRenderer.invoke("mave:config") as Promise<{ orchestratorUrl: string; clientToken?: string }>,
  cua: {
    revokeAll: () => ipcRenderer.invoke("mave:cua:revoke"),
    status: () => ipcRenderer.invoke("mave:cua:status"),
  },
  orchestrator: {
    status: () => ipcRenderer.invoke("mave:orchestrator:status"),
    restart: () => ipcRenderer.invoke("mave:orchestrator:restart"),
  },
};

contextBridge.exposeInMainWorld("mave", api);
contextBridge.exposeInMainWorld("os1", api);
