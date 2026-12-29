import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import Intake, { CaseList } from "./Intake.jsx";
import "./styles.css";

const params = new URLSearchParams(window.location.search);
const page = params.get("intake") ? <Intake id={params.get("intake")} /> : params.get("case") ? <App /> : <CaseList />;

createRoot(document.getElementById("root")).render(<StrictMode>{page}</StrictMode>);
