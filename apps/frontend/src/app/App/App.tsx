import { RouterProvider } from 'react-router/dom'
import { router } from '@/app/router/router'
import styles from './App.module.css'

export default function App() {
  return (
    <div className={`${styles.appRoot} antialiased`}>
      <RouterProvider router={router} />
    </div>
  )
}
