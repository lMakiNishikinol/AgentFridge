import { useState } from 'react'
import { RotateCcw, Save, TriangleAlert } from 'lucide-react'
import ModelField from '@/features/settings/components/ModelField/ModelField'
import Modal from '@/shared/components/Modal/Modal'
import { Button } from '@/shared/components/ui/Button/Button'
import {
  modelSettingsErrorMessage,
  type ModelSettingsData,
  type ModelSettingsInput,
} from '@/features/settings/api/modelSettingsProtocol'
import {
  beginResetConfirm,
  closeResetConfirm,
  closedResetConfirm,
  formFieldErrors,
  isFormDirty,
  modelSettingsFormSchema,
  modelSettingsView,
  openResetConfirm,
  settleResetConfirm,
  toFormValues,
  type ModelFieldErrors,
  type ResetConfirmState,
} from '@/features/settings/utils/modelSettingsView'
import { cn } from '@/shared/utils/cn'
import styles from './ModelSettingsForm.module.css'

interface ModelSettingsFormProps {
  data: ModelSettingsData
  saving: boolean
  resetting: boolean
  /** 保存成功的提示由页面持有，避免表单在数据回填重建时丢掉提示。 */
  notice: string
  onNotice: (message: string) => void
  onSave: (values: ModelSettingsInput) => Promise<ModelSettingsData | null>
  onReset: () => Promise<ModelSettingsData | null>
  onReload: (result: ModelSettingsData | null) => Promise<void>
}

/**
 * 表单初始值只取一次后端 effective；父级用 formSyncKey 作为 key，
 * 后端有效值变化时重建表单完成回填，因此这里不需要 effect 同步状态。
 */
export default function ModelSettingsForm({
  data,
  saving,
  resetting,
  notice,
  onNotice,
  onSave,
  onReset,
  onReload,
}: ModelSettingsFormProps) {
  const [form, setForm] = useState<ModelSettingsInput>(() => toFormValues(data.effective))
  const [saveError, setSaveError] = useState('')
  const [fieldErrors, setFieldErrors] = useState<ModelFieldErrors>({})
  const [confirm, setConfirm] = useState<ResetConfirmState>(closedResetConfirm)
  const [resetError, setResetError] = useState('')
  const view = modelSettingsView(data)
  const busy = saving || resetting
  const dirty = isFormDirty(form, data.effective)
  const canSave = dirty && !busy
  const canReset = data.overridden && !busy

  const handleSave = async () => {
    onNotice('')
    setSaveError('')
    const parsed = modelSettingsFormSchema.safeParse(form)
    setFieldErrors(formFieldErrors(form))
    if (!parsed.success) {
      setSaveError('请先修正标注的字段，再保存。')
      return
    }
    try {
      const saved = await onSave(parsed.data)
      await onReload(saved)
      const embeddingChanged =
        parsed.data.embedding_model.trim() !== data.effective.embedding_model.trim()
      onNotice(
        embeddingChanged
          ? '模型设置已保存。向量模型已更换，但已有向量索引仍然失效，需要重建索引后检索才会更新。'
          : '模型设置已保存，后续请求会使用新的有效值。',
      )
    } catch (error) {
      setSaveError(modelSettingsErrorMessage(error))
    }
  }

  const handleConfirmReset = async () => {
    const next = beginResetConfirm(confirm)
    // 未打开对话框或正在提交时一律忽略，避免重复 reset。
    if (!next) return
    setConfirm(next)
    setResetError('')
    try {
      const restored = await onReset()
      await onReload(restored)
      setConfirm(settleResetConfirm(next, true))
      setFieldErrors({})
      setSaveError('')
      onNotice('已恢复后端默认值。')
    } catch (error) {
      setResetError(modelSettingsErrorMessage(error))
      setConfirm(settleResetConfirm(next, false))
    }
  }

  return (
    <section className={styles.sheet} aria-label="模型设置">
      <header className={styles.status}>
        <span className={cn(styles.chip, view.overridden && styles.chipCustom)}>
          {view.statusText}
        </span>
        <span className={styles.updated}>{view.updatedText}</span>
      </header>
      <div className={styles.fields}>
        {view.fields.map((field) => (
          <ModelField
            key={field.key}
            field={field}
            value={form[field.key]}
            disabled={busy}
            error={fieldErrors[field.key]}
            onChange={(value) => {
              setForm((current) => ({ ...current, [field.key]: value }))
              setFieldErrors((current) => ({ ...current, [field.key]: undefined }))
            }}
          />
        ))}
      </div>
      <p className={styles.hint}>清空输入框不等于恢复默认；要回到后端默认值，请使用“恢复默认”。</p>
      {saveError && (
        <p className={styles.error} role="alert">
          {saveError}
        </p>
      )}
      {notice && (
        <p className={styles.success} role="status">
          {notice}
        </p>
      )}
      <div className={styles.actions}>
        <Button onClick={() => void handleSave()} disabled={!canSave}>
          <Save size={15} />
          {saving ? '正在保存…' : '保存设置'}
        </Button>
        <Button
          variant="outline"
          disabled={!canReset}
          onClick={() => {
            setResetError('')
            setConfirm(openResetConfirm())
          }}
        >
          <RotateCcw size={15} />
          恢复默认
        </Button>
        <span className={styles.actionHint}>
          {busy ? '正在提交，请稍候…' : dirty ? '' : '尚未修改'}
        </span>
      </div>
      <p className={styles.footnote}>
        保存只改后端配置，不会重建向量索引，也不影响已生成的历史数据。恢复默认后，已保存的自定义值会被覆盖。
      </p>

      {confirm.open && (
        <Modal
          title="恢复默认模型设置？"
          description="三个模型都会改回后端 .env 提供的默认值，已保存的自定义值将丢失。"
          onClose={() => {
            if (confirm.pending) return
            setConfirm(closeResetConfirm())
          }}
        >
          <div className={styles.dialog}>
            <p className={styles.dialogText}>恢复后的默认值：</p>
            <ul className={styles.defaultList}>
              {view.fields.map((field) => (
                <li key={field.key}>
                  <span>{field.label}</span>
                  <code>{data.defaults[field.key].trim() || '后端未配置'}</code>
                </li>
              ))}
            </ul>
            <p className={styles.dialogWarn}>
              <TriangleAlert size={15} aria-hidden="true" />
              <span>
                如果恢复后向量模型发生变化，已有向量索引会失效，需要重建索引后检索才会更新。
              </span>
            </p>
            {resetError && (
              <p className={styles.error} role="alert">
                {resetError}
              </p>
            )}
            <div className={styles.dialogActions}>
              <Button
                variant="outline"
                disabled={confirm.pending}
                onClick={() => setConfirm(closeResetConfirm())}
              >
                取消
              </Button>
              <Button
                variant="destructive"
                disabled={confirm.pending}
                onClick={() => void handleConfirmReset()}
              >
                {confirm.pending ? '正在恢复…' : '确认恢复默认'}
              </Button>
            </div>
          </div>
        </Modal>
      )}
    </section>
  )
}
