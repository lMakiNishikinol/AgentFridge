import { useState, type FormEvent } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import Modal from '@/shared/components/Modal/Modal'
import { Button } from '@/shared/components/ui/Button/Button'
import { Input } from '@/shared/components/ui/Input/Input'
import { Textarea } from '@/shared/components/ui/Textarea/Textarea'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import { businessDate } from '@/shared/utils/businessTime'
import type { TrialInput } from '@/features/experiments/types/experiments'
import styles from './TrialDialog.module.css'

interface ChangeRow {
  field: string
  from: string
  to: string
}

/** 记录一次试做；改动可以全空，只记“今天按这个配方做过一次”。 */
export default function TrialDialog({
  title,
  trigger,
  onClose,
  onSave,
}: {
  title: string
  trigger: HTMLElement | null
  onClose: () => void
  onSave: (input: TrialInput) => Promise<void>
}) {
  const [madeAt, setMadeAt] = useState(businessDate())
  const [note, setNote] = useState('')
  const [changes, setChanges] = useState<ChangeRow[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  function updateRow(index: number, patch: Partial<ChangeRow>) {
    setChanges((current) =>
      current.map((row, position) =>
        position === index ? { ...row, ...patch } : row,
      ),
    )
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!madeAt) {
      setError('请选择试做日期')
      return
    }
    if (note.trim().length > 1000) {
      setError('备注最多 1000 字')
      return
    }
    setBusy(true)
    setError('')
    try {
      await onSave({ made_at: madeAt, changes, note })
    } catch (cause) {
      setError(requestErrorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      title={`记录试做 · ${title}`}
      description="改动可以留空；只记录这次实际做了什么。"
      returnFocus={trigger}
      onClose={() => {
        if (!busy) onClose()
      }}
    >
      <form className={styles.form} onSubmit={submit}>
        <label>
          试做日期
          <Input
            type="date"
            aria-label="试做日期"
            value={madeAt}
            onChange={(event) => setMadeAt(event.target.value)}
          />
        </label>
        <fieldset className={styles.changes}>
          <legend>配方改动（可留空）</legend>
          {changes.map((row, index) => (
            <div className={styles.row} key={index}>
              <Input
                aria-label={`改动 ${index + 1} 的字段`}
                placeholder="字段，如 盐"
                maxLength={64}
                value={row.field}
                onChange={(event) =>
                  updateRow(index, { field: event.target.value })
                }
              />
              <Input
                aria-label={`改动 ${index + 1} 的原值`}
                placeholder="原值"
                value={row.from}
                onChange={(event) =>
                  updateRow(index, { from: event.target.value })
                }
              />
              <Input
                aria-label={`改动 ${index + 1} 的新值`}
                placeholder="新值"
                value={row.to}
                onChange={(event) => updateRow(index, { to: event.target.value })}
              />
              <Button
                variant="ghost"
                size="icon"
                aria-label={`删除改动 ${index + 1}`}
                onClick={() =>
                  setChanges((current) =>
                    current.filter((_, position) => position !== index),
                  )
                }
              >
                <Trash2 size={16} />
              </Button>
            </div>
          ))}
          <Button
            variant="outline"
            size="sm"
            onClick={() =>
              setChanges((current) => [
                ...current,
                { field: '', from: '', to: '' },
              ])
            }
          >
            <Plus size={13} />
            添加改动
          </Button>
        </fieldset>
        <label>
          备注
          <Textarea
            aria-label="试做备注"
            maxLength={1000}
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
        </label>
        {error && (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
        <div className={styles.actions}>
          <Button variant="outline" disabled={busy} onClick={onClose}>
            取消
          </Button>
          <Button type="submit" disabled={busy}>
            {busy ? '保存中…' : '保存试做'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}
