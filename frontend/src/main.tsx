import React from "react";
import ReactDOM from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { HashRouter } from "react-router-dom";
import App from "./app/App";
import { ScopeProvider } from "./hooks/useApp";
import "./index.css";

const client = new QueryClient({ defaultOptions: { queries: { staleTime: 2000, retry: 1, refetchOnWindowFocus: false } } });

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={client}>
      <HashRouter><ScopeProvider><App /></ScopeProvider></HashRouter>
    </QueryClientProvider>
  </React.StrictMode>,
);
