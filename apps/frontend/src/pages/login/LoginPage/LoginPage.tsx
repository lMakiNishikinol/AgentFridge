import { useState } from 'react'
import { ArrowRight, Eye, EyeOff, Leaf, Loader2, Refrigerator, ShieldCheck } from 'lucide-react'
import { z } from 'zod'
import BrandMark from '@/shared/components/BrandMark/BrandMark'
import ThemeToggle from '@/shared/components/ThemeToggle/ThemeToggle'
import { Button } from '@/shared/components/ui/Button/Button'
import { Input } from '@/shared/components/ui/Input/Input'
import { Label } from '@/shared/components/ui/Label/Label'
import { Field } from '@/shared/components/ui/Field/Field'
import { FieldError } from '@/shared/components/ui/FieldError/FieldError'
import { useAppForm } from '@/shared/forms/useAppForm'
import { requestErrorMessage, apiFailure } from '@/shared/api/apiResponse'
import { useSessionActions } from '@/features/session/hooks/useSessionActions'
import { useSession } from '@/features/session/hooks/useSession'
import { previewEnabled } from '@/features/session/stores/usePreviewSessionStore'
import styles from './LoginPage.module.css'

const loginSchema = z.object({
  account: z.string().trim().min(1, '请输入账号'),
  password: z.string().min(1, '请输入密码'),
})

export default function LoginPage() {
  const form = useAppForm(loginSchema, { defaultValues: { account: '', password: '' } })
  const [showPassword, setShowPassword] = useState(false)
  const { login, enterPreview } = useSessionActions()
  const { error } = useSession()
  return (
    <main className={styles.page}>
      <title>登录 · AgentFridge</title>
      <div className={styles.themeControl}>
        <ThemeToggle />
      </div>
      <section className={styles.brandPanel} aria-label="家庭冰箱助手">
        <BrandMark />
        <div className={styles.brandStory}>
          <div className={styles.illustration} aria-hidden="true">
            <span className={styles.orbit} />
            <Refrigerator className={styles.fridge} strokeWidth={1} />
            <span className={styles.leaf}>
              <Leaf size={26} strokeWidth={1.5} />
            </span>
            <span className={styles.foodNote}>从食材，到好好吃饭</span>
          </div>
          <p className={styles.eyebrow}>A LITTLE LESS WASTE. A LITTLE MORE CARE.</p>
          <h1>
            让每一餐，
            <br />
            都有新的可能。
          </h1>
          <p className={styles.storyDescription}>
            连接你的食材、灵感与饮食偏好，
            <br />
            把平凡的日常，过得新鲜一点。
          </p>
        </div>
        <p className={styles.brandFooter}>
          为家里的每一份食材，多想一步。<span>AgentFridge</span>
        </p>
      </section>
      <section className={styles.loginPanel}>
        <div className={styles.mobileBrand}>
          <BrandMark />
        </div>
        <div className={styles.formContainer}>
          <p className={styles.welcome}>欢迎回家</p>
          <h2>登录你的家庭空间</h2>
          <p className={styles.formSubtitle}>从一餐开始，让生活井井有条。</p>
          <form
            noValidate
            className={styles.form}
            onSubmit={form.handleSubmit(async (values) => {
              await login.mutateAsync(values).catch(() => undefined)
            })}
          >
            <Field>
              <Label htmlFor="account">账号</Label>
              <Input
                id="account"
                autoComplete="username"
                placeholder="输入家庭账号"
                {...form.register('account')}
                aria-invalid={Boolean(form.formState.errors.account)}
                aria-describedby={form.formState.errors.account ? 'account-error' : undefined}
              />
              <FieldError id="account-error" errors={[form.formState.errors.account]} />
            </Field>
            <Field>
              <Label htmlFor="password">密码</Label>
              <div className={styles.passwordField}>
                <Input
                  id="password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  placeholder="输入密码"
                  {...form.register('password')}
                  aria-invalid={Boolean(form.formState.errors.password)}
                  aria-describedby={form.formState.errors.password ? 'password-error' : undefined}
                />
                <button
                  type="button"
                  className={styles.passwordToggle}
                  onClick={() => setShowPassword(!showPassword)}
                  aria-label={showPassword ? '隐藏密码' : '显示密码'}
                >
                  {showPassword ? <EyeOff size={17} /> : <Eye size={17} />}
                </button>
              </div>
              <FieldError id="password-error" errors={[form.formState.errors.password]} />
            </Field>
            {login.isError && (
              <p role="alert" className={styles.formError}>
                {/* The server uses one 401 code for bad credentials and expired
                    sessions; on the login form it always means the credentials. */}
                {apiFailure(login.error)?.code === 'UNAUTHENTICATED'
                  ? '账号或密码不正确，请重试。'
                  : requestErrorMessage(login.error)}
              </p>
            )}
            <Button type="submit" className={styles.submit} disabled={form.formState.isSubmitting}>
              {form.formState.isSubmitting ? (
                <Loader2 className={styles.spinner} size={18} />
              ) : (
                '登录并继续'
              )}
              <ArrowRight size={17} />
            </Button>
          </form>
          {previewEnabled && (
            <div className={styles.preview}>
              <span>想先看看界面？</span>
              <Button
                variant="ghost"
                className={styles.previewButton}
                onClick={() => {
                  void enterPreview()
                }}
              >
                进入界面预览 <ArrowRight size={14} />
              </Button>
            </div>
          )}
          {error && (
            <p className={styles.connectionNote}>
              家庭服务暂未连接。
              {previewEnabled ? '你可以先进入界面预览。' : '请确认服务已启动后重试。'}
            </p>
          )}
          <p className={styles.sessionNote}>
            <ShieldCheck size={15} />
            仅访问当前家庭的授权空间
          </p>
        </div>
        <p className={styles.loginFooter}>食材不被忘记，生活更有余地。</p>
      </section>
    </main>
  )
}
