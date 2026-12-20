import axios from "axios"
import { API } from "./base"
import { scheduledTaskApi } from "../../../frontend-shared/scheduledTaskApi.mjs"

export const scheduledTasks = scheduledTaskApi(axios, API)
