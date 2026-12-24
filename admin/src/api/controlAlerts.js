import axios from "axios"
import { API } from "./base"

export function getControlAlerts(params = {}, signal) {
  return axios.get(`${API}/api/control-alerts`, { params, signal })
}

export function acknowledgeControlAlert(alertId) {
  return axios.post(`${API}/api/control-alerts/${alertId}/acknowledge`)
}

export function acknowledgeSelectedControlAlerts(ids) {
  return axios.post(`${API}/api/control-alerts/acknowledge-selected`, ids)
}
