import axios from "axios"
import { API } from "./base"
import { notificationApi } from "../../../frontend-shared/notificationApi.mjs"

export const notifications = notificationApi(axios, API)
