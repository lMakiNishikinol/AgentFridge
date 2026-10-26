import axios from 'axios'

export const http = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api/v1',
  adapter: 'xhr',
  withCredentials: true,
  timeout: 15_000,
})
