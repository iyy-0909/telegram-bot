export function scheduledTaskApi(http, base = "") {
  const path = base + "/api/scheduled-tasks"
  return {
    cloneOptions: () => http.get(path + "/clone-options"),
    list: () => http.get(path),
    create: payload => http.post(path, payload),
    update: (id, payload) => http.put(`${path}/${id}`, payload),
    setEnabled: (id, enabled) => http.patch(`${path}/${id}/enabled`, { enabled }),
    remove: id => http.delete(`${path}/${id}`),
  }
}
