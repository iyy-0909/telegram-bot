function videoForm(payload, file) {
  const form = new FormData()
  form.append("payload", JSON.stringify(payload))
  form.append("video", file, file.name)
  return form
}

export function scheduledTaskApi(http, base = "") {
  const path = base + "/api/scheduled-tasks"
  return {
    cloneOptions: () => http.get(path + "/clone-options"),
    list: () => http.get(path),
    receipt: request_id => http.post(path + "/receipt", { request_id }),
    create: (payload, file, onUploadProgress) => file
      ? http.post(path + "/video", videoForm(payload, file), { timeout: 300000, onUploadProgress })
      : http.post(path, payload),
    update: (id, payload, file, onUploadProgress) => file
      ? http.put(`${path}/${id}/video`, videoForm(payload, file), { timeout: 300000, onUploadProgress })
      : http.put(`${path}/${id}`, payload),
    previewVideo: (id, signal) => http.get(`${path}/${id}/video`, { responseType: "blob", timeout: 120000, signal }),
    setEnabled: (id, enabled, revision) => http.patch(`${path}/${id}/enabled`, { enabled, revision }),
    remove: id => http.delete(`${path}/${id}`),
  }
}
