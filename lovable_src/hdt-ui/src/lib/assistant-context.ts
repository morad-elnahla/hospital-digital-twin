// A decision and a simulator preview are different subjects, even at the same time.
export function selectPreview(id: string, beds?: number) {
  sessionStorage.removeItem("selectedDecision");
  sessionStorage.setItem("selectedSimulation", id);
  if (beds === undefined) sessionStorage.removeItem("selectedSimulationBeds");
  else sessionStorage.setItem("selectedSimulationBeds", String(beds));
}

export function selectSavedDecision(id: string) {
  sessionStorage.removeItem("selectedSimulation");
  sessionStorage.removeItem("selectedSimulationBeds");
  sessionStorage.setItem("selectedDecision", id);
}

export function assistantContext() {
  const decision = sessionStorage.getItem("selectedDecision");
  if (decision) return { decision_id: decision };
  const simulation = sessionStorage.getItem("selectedSimulation");
  const beds = sessionStorage.getItem("selectedSimulationBeds");
  return {
    simulation_id: simulation,
    selected_beds: simulation && beds !== null ? Number(beds) : undefined,
  };
}
