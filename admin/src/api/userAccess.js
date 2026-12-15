import axios from "axios"
import { API } from "./base"
import { planApi } from "../../../frontend-shared/planApi.mjs"

export const myPlan = planApi(axios, API)

export function getPlanRequests() {
  return axios.get(`${API}/api/admin/plan-requests`)
}

export function reviewPlanRequest(id, action, reason) {
  return axios.post(`${API}/api/admin/plan-requests/${id}/review`, { action, reason })
}

export function getFeatureCatalog() {
  return axios.get(`${API}/api/admin/features`)
}

export function getAdminUsers() {
  return axios.get(`${API}/api/admin/users`)
}

export function updateAdminUserAccess(id, data) {
  return axios.patch(`${API}/api/admin/users/${id}/access`, data)
}
