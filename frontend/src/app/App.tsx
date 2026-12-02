import { Suspense, lazy } from "react";
import { Route, Routes } from "react-router-dom";
import { Loading } from "../components/ui";
import Layout from "./Layout";
import Overview from "../features/dashboard/Overview";
import TraceList from "../features/traces/TraceList";
import TraceDetail from "../features/traces/TraceDetail";
import GraphPage from "../features/traces/GraphPage";
import Tools from "../features/tools/Tools";
import ReplayLab from "../features/replay/ReplayLab";
import EvaluationStudio from "../features/evaluation/EvaluationStudio";
import ComparePage from "../features/compare/ComparePage";
const Analytics = lazy(() => import("../features/analytics/Analytics")); // recharts is only loaded when needed
import Settings from "../features/settings/Settings";

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Overview />} />
        <Route path="traces" element={<TraceList />} />
        <Route path="traces/:traceId" element={<TraceDetail />} />
        <Route path="graph" element={<GraphPage />} />
        <Route path="graph/:traceId" element={<TraceDetail initialView="graph" />} />
        <Route path="tools" element={<Tools />} />
        <Route path="analytics" element={<Suspense fallback={<Loading />}><Analytics /></Suspense>} />
        <Route path="replay" element={<ReplayLab />} />
        <Route path="eval" element={<EvaluationStudio />} />
        <Route path="compare" element={<ComparePage />} />
        <Route path="settings" element={<Settings />} />
        <Route path="*" element={<div className="py-10 text-center text-muted">Page not found</div>} />
      </Route>
    </Routes>
  );
}
