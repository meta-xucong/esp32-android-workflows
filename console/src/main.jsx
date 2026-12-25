import React from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App.jsx";
import "./styles.css";
import "./boards.css";
import "./easy.css";
import "./phone.css";
import "./assistant.css";
import "./circuit.css";
import "./light-tech.css";
import "./remote-spectrum.css";
import { AppearanceProvider } from "./Appearance";

createRoot(document.getElementById("root")).render(
    <React.StrictMode>
        <AppearanceProvider><App /></AppearanceProvider>
    </React.StrictMode>,
);
