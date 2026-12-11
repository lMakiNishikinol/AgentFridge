import { createBrowserRouter, type LoaderFunctionArgs } from 'react-router'
import AuthEntryLayout from '@/app/layouts/AuthEntryLayout/AuthEntryLayout'
import ProtectedLayout from '@/app/layouts/ProtectedLayout/ProtectedLayout'
import { isConversationId } from '@/features/chat/utils/conversationId'
import NotFoundPage from '@/pages/error/NotFoundPage/NotFoundPage'
import RouteErrorPage from '@/pages/error/RouteErrorPage/RouteErrorPage'

function validateConversationRoute({ params }: LoaderFunctionArgs) {
  if (!isConversationId(params.id)) {
    throw {
      kind: 'appRouteError',
      status: 404,
      title: '没有找到这段对话',
      message: '请检查对话地址，或返回入口开始新对话。',
      retryable: false,
    } satisfies AppRouteError
  }
  return null
}

export const router = createBrowserRouter([
  {
    path: '/',
    hydrateFallbackElement: (
      <main
        className="grid min-h-dvh place-items-center text-sm text-muted-foreground"
        role="status"
      >
        正在打开家庭空间…
      </main>
    ),
    errorElement: <RouteErrorPage />,
    children: [
      {
        element: <AuthEntryLayout />,
        children: [
          {
            index: true,
            lazy: () =>
              import('@/pages/login/LoginPage/LoginPage').then(
                ({ default: Component }) => ({
                  Component,
                }),
              ),
          },
          {
            path: 'login',
            lazy: () =>
              import('@/pages/login/LoginPage/LoginPage').then(
                ({ default: Component }) => ({
                  Component,
                }),
              ),
          },
        ],
      },
      {
        element: <ProtectedLayout />,
        children: [
          {
            lazy: () =>
              import('@/app/layouts/AppLayout/AppLayout').then(
                ({ default: Component }) => ({
                  Component,
                }),
              ),
            children: [
              {
                path: 'chat',
                lazy: () =>
                  import('@/app/layouts/ChatLayout/ChatLayout').then(
                    ({ default: Component }) => ({
                      Component,
                    }),
                  ),
                children: [
                  {
                    index: true,
                    lazy: () =>
                      import('@/pages/chat/ChatPage/ChatPage').then(
                        ({ default: Component }) => ({
                          Component,
                        }),
                      ),
                  },
                  {
                    path: 'main/:id',
                    loader: validateConversationRoute,
                    lazy: () =>
                      import('@/pages/chat/ChatPage/ChatPage').then(
                        ({ default: Component }) => ({
                          Component,
                        }),
                      ),
                  },
                ],
              },
              {
                path: 'fridge',
                lazy: () =>
                  import('@/pages/fridge/FridgePage/FridgePage').then(
                    ({ default: Component }) => ({
                      Component,
                    }),
                  ),
              },
              {
                path: 'recipes',
                lazy: () =>
                  import('@/pages/recipes/RecipesPage/RecipesPage').then(
                    ({ default: Component }) => ({ Component }),
                  ),
              },
              {
                // 食材事件页放在 features/foodEvents 内，页面与 API 同目录维护。
                path: 'food-events',
                lazy: () =>
                  import('@/features/foodEvents/FoodEventsPage/FoodEventsPage').then(
                    ({ default: Component }) => ({ Component }),
                  ),
              },
              {
                path: 'profile',
                lazy: () =>
                  import('@/pages/profile/ProfilePage/ProfilePage').then(
                    ({ default: Component }) => ({ Component }),
                  ),
              },
              {
                path: 'settings/models',
                lazy: () =>
                  import('@/pages/settings/ModelSettingsPage/ModelSettingsPage').then(
                    ({ default: Component }) => ({ Component }),
                  ),
              },
              {
                path: 'about',
                lazy: () =>
                  import('@/pages/about/AboutPage/AboutPage').then(
                    ({ default: Component }) => ({
                      Component,
                    }),
                  ),
              },
            ],
          },
        ],
      },
      { path: '*', element: <NotFoundPage /> },
    ],
  },
])
