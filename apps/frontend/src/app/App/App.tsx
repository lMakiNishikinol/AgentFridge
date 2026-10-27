import { RouterProvider } from 'react-router/dom'
import AppProviders from '@/app/providers/AppProviders/AppProviders'
import { router } from '@/app/router/router'
import styles from './App.module.css'

export default function App() {
  return (
    <div className={`${styles.appRoot} antialiased`}>
      <AppProviders>
        <RouterProvider router={router} />
      </AppProviders>
    </div>
  )
}
