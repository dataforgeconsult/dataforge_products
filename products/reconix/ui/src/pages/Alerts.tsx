import React, { useState } from "react";
import { api } from "../lib/api";
import { Page } from "../components/Page";
import { Loading, Seg, useAsync, useToast } from "../components/ui";
import { AlertTable } from "./Recons";

export default function Alerts() {
  const toast = useToast();
  const [which, setWhich] = useState<"open" | "all">("open");
  const al = useAsync(() => api.alerts({ unacked_only: which === "open", limit: 500 }), [which], { poll: 30000 });
  return (
    <Page title="Alerts" actions={<Seg value={which} onChange={setWhich} options={[{ value: "open", label: "Open" }, { value: "all", label: "All" }]} />}>
      <div className="panel"><Loading loading={al.loading && !al.data} error={al.error}>
        <AlertTable alerts={al.data || []} onAck={async (id) => { await api.ackAlert(id); toast("Alert acknowledged"); al.reload(true); }} />
      </Loading></div>
    </Page>
  );
}
