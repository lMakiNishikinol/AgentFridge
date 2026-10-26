import { createBrowserRouter, type RouteObject } from 'react-router'
import HomePage from '@/pages/home/HomePage/HomePage'
import AboutPage from '@/pages/about/AboutPage/AboutPage'
import NotFoundPage from '@/pages/error/NotFoundPage/NotFoundPage'
import RouteErrorPage from '@/pages/error/RouteErrorPage/RouteErrorPage'

const developmentRoutes: RouteObject[] = import.meta.env.DEV
  ? [{
      path: '__dev/error',
      element: <></>,
      loader: () => {
        throw {
          kind: 'appRouteError',
          status: 503,
          title: '测试：服务暂时不可用',
          message: '这是开发环境主动抛出的错误，用于验证错误页面。重试会再次触发相同测试错误。',
          retryable: true,
        } satisfies AppRouteError
      },
    }]
  : []

export const router = createBrowserRouter([
  {
    path: '/',
    errorElement: <RouteErrorPage />,
    children: [
      { index: true, element: <HomePage /> },
      { path: 'about', element: <AboutPage /> },
      ...developmentRoutes,
      { path: '*', element: <NotFoundPage /> },
    ],
  },
])
