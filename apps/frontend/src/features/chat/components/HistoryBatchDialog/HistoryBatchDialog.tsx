import { z } from 'zod'
import type { ChatFolder, Conversation } from '@/features/chat/types/chat'
import type { BatchConversationAction } from '@/features/chat/utils/manageConversations'
import Modal from '@/shared/components/Modal/Modal'
import { Button } from '@/shared/components/ui/Button/Button'
import { useAppForm } from '@/shared/forms/useAppForm'
import styles from './HistoryBatchDialog.module.css'

const folderSchema = z.object({ folderId: z.string().min(1, '请选择文件夹') })

export default function HistoryBatchDialog({
  action,
  conversations,
  folders,
  pending,
  completed,
  onClose,
  onConfirm,
}: {
  action: BatchConversationAction
  conversations: Conversation[]
  folders: ChatFolder[]
  pending: boolean
  completed: number
  onClose: () => void
  onConfirm: (folderId?: string) => Promise<void>
}) {
  const form = useAppForm(folderSchema, { defaultValues: { folderId: '' } })
  const deleting = action === 'delete'
  return (
    <Modal
      title={
        deleting ? `删除 ${conversations.length} 段对话？` : '批量加入文件夹'
      }
      description={
        deleting
          ? '对话将移入回收站，可随时恢复。'
          : '每段对话归属一个文件夹，移动后保留归档状态。'
      }
      onClose={() => {
        if (!pending) onClose()
      }}
    >
      <form
        className={styles.form}
        onSubmit={form.handleSubmit(({ folderId }) => onConfirm(folderId))}
      >
        <p className={styles.count}>已选择 {conversations.length} 段对话</p>
        <ul className={styles.titles} aria-label="待批量处理的对话">
          {conversations.map((item) => (
            <li key={item.id}>{item.title}</li>
          ))}
        </ul>
        {!deleting && (
          <label className={styles.field}>
            目标文件夹
            <select {...form.register('folderId')} disabled={pending}>
              <option value="" disabled>
                请选择文件夹
              </option>
              {folders.map((folder) => (
                <option key={folder.id} value={folder.id}>
                  {folder.name}
                </option>
              ))}
            </select>
            {form.formState.errors.folderId && (
              <span role="alert">{form.formState.errors.folderId.message}</span>
            )}
          </label>
        )}
        {pending && (
          <p role="status">
            正在处理 {completed}/{conversations.length}…
          </p>
        )}
        <div className={styles.actions}>
          <Button variant="outline" disabled={pending} onClick={onClose}>
            取消
          </Button>
          {deleting ? (
            <Button
              variant="destructive"
              disabled={pending}
              onClick={() => void onConfirm()}
            >
              移入回收站
            </Button>
          ) : (
            <Button type="submit" disabled={pending}>
              加入文件夹
            </Button>
          )}
        </div>
      </form>
    </Modal>
  )
}
