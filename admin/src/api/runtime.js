import axios from "axios"
import { API } from "./base"

export function getOperations() {
  return axios.get(`${API}/api/runtime/operations`)
}

export function checkTaskDelivery({ kind, id, target, bot_id }) {
  return axios.post(`${API}/api/${kind}-tasks/${id}/check-delivery`, { target, bot_id })
}

export function getRuntimeDashboard() {
  return axios.get(`${API}/api/runtime/dashboard`, { params: { summary: true } })
}

export function getDistributionHealth(signal) {
  return axios.get(`${API}/api/runtime/distribution-health`, { signal })
}
