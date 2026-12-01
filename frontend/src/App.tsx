import { Routes, Route, Navigate } from "react-router-dom";
import { AppLayout } from "./components/AppLayout";
import { Workbench } from "./pages/Workbench";
import { Tasks } from "./pages/Tasks";
import { History } from "./pages/History";
import { Cases } from "./pages/Cases";
import { Assistant } from "./pages/Assistant";
import { Quality } from "./pages/Quality";
import { Settings } from "./pages/Settings";
import { Monitor } from "./pages/Monitor";
import { CaseScoring } from "./pages/CaseScoring";
import { Comparison } from "./pages/Comparison";

export default function App() {
  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route index element={<Navigate to="/workbench" replace />} />
        <Route path="/workbench" element={<Workbench />} />
        <Route path="/tasks" element={<Tasks />} />
        <Route path="/history" element={<History />} />
        <Route path="/cases" element={<Cases />} />
        <Route path="/assistant" element={<Assistant />} />
        <Route path="/quality" element={<Quality />} />
        <Route path="/monitor" element={<Monitor />} />
        <Route path="/scoring" element={<CaseScoring />} />
        <Route path="/comparison" element={<Comparison />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="*" element={<Navigate to="/workbench" replace />} />
      </Route>
    </Routes>
  );
}
