"use client";

import { HeaderBar } from "@/components/HeaderBar";
import { ImportDatasetModal } from "@/components/ImportDatasetModal";
import { Sidebar } from "@/components/Sidebar";
import { AnalysisWorkspaceView } from "@/components/views/AnalysisWorkspaceView";
import { DatasetsView } from "@/components/views/DatasetsView";
import { DatasetInsightsView } from "@/components/views/DatasetInsightsView";
import { VariableDictionaryView } from "@/components/views/VariableDictionaryView";
import { DatasetProvider, useDataset } from "@/context/DatasetProvider";

function MainContent() {
  const { nav } = useDataset();

  return (
    <div className="min-h-0 flex-1">
      {nav === "workspace" && <AnalysisWorkspaceView />}
      {nav === "datasets" && <DatasetsView />}
      {nav === "insights" && <DatasetInsightsView />}
      {nav === "dictionary" && <VariableDictionaryView />}
    </div>
  );
}

export function SecureQueryApp() {
  return (
    <DatasetProvider>
      <div className="flex h-screen overflow-hidden bg-white text-[15px] text-[#111827]">
        <Sidebar />
        <div className="flex min-w-0 flex-1 flex-col">
          <HeaderBar />
          <MainContent />
        </div>
      </div>
      <ImportDatasetModal />
    </DatasetProvider>
  );
}
