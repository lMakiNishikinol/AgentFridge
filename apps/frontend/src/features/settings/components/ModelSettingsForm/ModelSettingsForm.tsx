import { useEffect, useState } from 'react'
import { z } from 'zod'
import { useAppForm } from '@/shared/forms/useAppForm'
import { http } from '@/shared/api/http'
import { readApiData } from '@/shared/api/apiResponse'
import { Button } from '@/shared/components/ui/Button/Button'
import { Input } from '@/shared/components/ui/Input/Input'
import { Label } from '@/shared/components/ui/Label/Label'
import {
  modelSettingsErrorMessage,
  type ModelSettingsData,
  type ConnectionSettingsInput,
  type ModelPurpose,
} from '@/features/settings/api/modelSettingsProtocol'
import styles from './ModelSettingsForm.module.css'

const purposes = ['chat', 'vision', 'embedding'] as const
const labels = { chat: '聊天模型', vision: '识图模型', embedding: '向量模型' }
const connection = z.object({
  name: z.string().trim().min(1, '请填写模型名称'),
  base: z.string().trim(),
  key: z.string(),
  clear: z.boolean(),
})
const schema = z.object({
  chat: connection,
  vision: connection,
  embedding: connection,
})
interface Props {
  data: ModelSettingsData
  saving: boolean
  resetting: boolean
  notice: string
  onNotice: (message: string) => void
  onSave: (input: ConnectionSettingsInput) => Promise<ModelSettingsData | null>
  onReset: () => Promise<ModelSettingsData | null>
  onReload: (result: ModelSettingsData | null) => Promise<void>
}
export default function ModelSettingsForm({
  data,
  saving,
  resetting,
  notice,
  onNotice,
  onSave,
  onReset,
  onReload,
}: Props) {
  const defaults = (purpose: ModelPurpose) => ({
    name: data.effective[`${purpose}_model`],
    base: data.connections[purpose]?.base_url ?? '',
    key: '',
    clear: false,
  })
  const form = useAppForm(schema, {
    defaultValues: {
      chat: defaults('chat'),
      vision: defaults('vision'),
      embedding: defaults('embedding'),
    },
  })
  const reset = form.reset
  useEffect(() => {
    const values = (purpose: ModelPurpose) => ({
      name: data.effective[`${purpose}_model`],
      base: data.connections[purpose]?.base_url ?? '',
      key: '',
      clear: false,
    })
    reset(
      {
        chat: values('chat'),
        vision: values('vision'),
        embedding: values('embedding'),
      },
      { keepDirtyValues: true },
    )
  }, [data, reset])
  const [error, setError] = useState('')
  const [testing, setTesting] = useState<ModelPurpose | null>(null)
  const [resetConfirm, setResetConfirm] = useState(false)
  const [working, setWorking] = useState(false)
  const busy = saving || resetting || Boolean(testing) || working
  const save =
    (purpose: ModelPurpose, test = false) =>
    async () => {
      if (busy || !(await form.trigger(purpose))) return
      setError('')
      onNotice('')
      const row = form.getValues(purpose)
      if (row.base && !/^https?:\/\//.test(row.base)) {
        setError('API 地址应以 http:// 或 https:// 开头')
        return
      }
      setWorking(true)
      try {
        await onReload(
          await onSave({
            [`${purpose}_model`]: row.name,
            connections: {
              [purpose]: {
                base_url: row.base,
                ...(row.key ? { api_key: row.key } : {}),
                clear_key: row.clear,
              },
            },
          }),
        )
        form.resetField(`${purpose}.key`, { defaultValue: '' })
        form.resetField(`${purpose}.clear`, { defaultValue: false })
        form.resetField(`${purpose}.name`, { defaultValue: row.name })
        form.resetField(`${purpose}.base`, { defaultValue: row.base })
        if (test) {
          setTesting(purpose)
          const response = await http.post<unknown>(
            `/settings/models/${purpose}/test`,
            undefined,
            { timeout: 35_000 },
          )
          readApiData(response.data, z.object({ connected: z.literal(true) }))
          onNotice(`${labels[purpose]}连接成功`)
        } else onNotice(`${labels[purpose]}已保存`)
      } catch (cause) {
        setError(modelSettingsErrorMessage(cause))
      } finally {
        setTesting(null)
        setWorking(false)
      }
    }
  return (
    <section className={styles.sheet} aria-label="模型设置">
      <div className={styles.fields}>
        {purposes.map((purpose) => (
          <fieldset key={purpose} className={styles.connection} disabled={busy}>
            <legend>{labels[purpose]}</legend>
            <Label htmlFor={`${purpose}-name`}>模型名称</Label>
            <Input
              id={`${purpose}-name`}
              {...form.register(`${purpose}.name`)}
              placeholder="服务商提供的模型名称"
            />
            {form.formState.errors[purpose]?.name && (
              <p role="alert">
                {form.formState.errors[purpose]?.name?.message}
              </p>
            )}
            <Label htmlFor={`${purpose}-base`}>API 地址</Label>
            <Input
              id={`${purpose}-base`}
              {...form.register(`${purpose}.base`)}
              placeholder="https://api.example.com/v1"
            />
            <Label htmlFor={`${purpose}-key`}>
              API Key{' '}
              {data.connections[purpose]?.key_configured ? '· 已配置' : ''}
            </Label>
            <Input
              id={`${purpose}-key`}
              type="password"
              autoComplete="new-password"
              {...form.register(`${purpose}.key`)}
              placeholder="留空保留已有 Key"
            />
            {data.connections[purpose]?.key_configured && (
              <label>
                <input type="checkbox" {...form.register(`${purpose}.clear`)} />{' '}
                清除已保存的 Key
              </label>
            )}
            {purpose === 'embedding' && (
              <p className={styles.hint}>更换模型后需重建知识库向量索引。</p>
            )}
            <div className={styles.actions}>
              <Button disabled={busy} onClick={() => void save(purpose)()}>
                保存
              </Button>
              <Button
                disabled={busy}
                variant="outline"
                onClick={() => void save(purpose, true)()}
              >
                {testing === purpose ? '测试中…' : '保存并测试连接'}
              </Button>
            </div>
          </fieldset>
        ))}
      </div>
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p className={styles.success} role="status">
          {notice}
        </p>
      )}
      {!resetConfirm ? (
        <Button
          variant="ghost"
          disabled={busy}
          onClick={() => setResetConfirm(true)}
        >
          恢复默认设置
        </Button>
      ) : (
        <div className={styles.actions}>
          <span>清除全部自定义模型和连接？</span>
          <Button
            variant="destructive"
            disabled={busy}
            onClick={() => {
              void (async () => {
                try {
                  await onReload(await onReset())
                  setResetConfirm(false)
                  onNotice('已恢复默认设置')
                } catch (cause) {
                  setError(modelSettingsErrorMessage(cause))
                }
              })()
            }}
          >
            确认恢复
          </Button>
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => setResetConfirm(false)}
          >
            取消
          </Button>
        </div>
      )}
    </section>
  )
}
