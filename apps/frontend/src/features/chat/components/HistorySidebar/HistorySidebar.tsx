import { useState } from 'react'
import { NavLink } from 'react-router'
import { Dialog } from 'radix-ui'
import { ClipboardList, House, Search, SquarePen, X } from 'lucide-react'
import {
  useChatManagement,
  useConversations,
} from '@/features/chat/hooks/useChat'
import { useChatDraftStore } from '@/features/chat/stores/useChatDraftStore'
import { useSession } from '@/features/session/hooks/useSession'
import HistoryGroup from '@/features/chat/components/HistoryGroup/HistoryGroup'
import HistoryBatchDialog from '@/features/chat/components/HistoryBatchDialog/HistoryBatchDialog'
import { useBatchChatManagement } from '@/features/chat/hooks/useBatchChatManagement'
import type { Conversation } from '@/features/chat/types/chat'
import type {
  BatchConversationAction,
  BatchConversationResult,
} from '@/features/chat/utils/manageConversations'
import { usePendingProposals } from '@/features/proposals/hooks/usePendingProposals'
import ProposalDialog from '@/features/proposals/components/ProposalDialog/ProposalDialog'
import { proposalKindLabel } from '@/features/proposals/api/proposalProtocol'
import { Input } from '@/shared/components/ui/Input/Input'
import { Button } from '@/shared/components/ui/Button/Button'
import Modal from '@/shared/components/Modal/Modal'
import { useAppForm } from '@/shared/forms/useAppForm'
import { displayTime } from '@/shared/utils/businessTime'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import { z } from 'zod'
import styles from './HistorySidebar.module.css'
const folderSchema = z.object({
  name: z.string().trim().min(1, '请填写文件夹名称').max(80, '名称最多 80 字'),
})

export default function HistorySidebar({
  mobile = false,
  onSelect,
}: {
  mobile?: boolean
  onSelect?: () => void
}) {
  const [search, setSearch] = useState('')
  const [view, setView] = useState<'active' | 'archived' | 'trash'>('active')
  const [folderId, setFolderId] = useState<string | null>(null)
  const [selecting, setSelecting] = useState(false)
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  const [batchDialog, setBatchDialog] = useState<{
    action: BatchConversationAction
    conversations: Conversation[]
  } | null>(null)
  const [batchResult, setBatchResult] =
    useState<BatchConversationResult | null>(null)
  const batch = useBatchChatManagement()
  const clearSelection = () => {
    setSelectedIds(new Set())
    setBatchResult(null)
  }
  const [folderDialog, setFolderDialog] = useState<{
    id: string | null
    deleting: boolean
  } | null>(null)
  const { folders, saveFolder } = useChatManagement()
  const folderForm = useAppForm(folderSchema, { defaultValues: { name: '' } })
  const conversations = useConversations()
  const pendingProposals = usePendingProposals()
  const [proposalRef, setProposalRef] = useState<string | null>(null)
  const resetDraft = useChatDraftStore((state) => state.reset)
  const { session } = useSession()
  const visible = (conversations.data ?? []).filter(
    (item) =>
      (view === 'trash'
        ? Boolean(item.deletedAt)
        : !item.deletedAt &&
          Boolean(item.archived) === (view === 'archived')) &&
      (!folderId || item.folderId === folderId) &&
      item.title
        .toLocaleLowerCase()
        .includes(search.trim().toLocaleLowerCase()),
  )
  // Bulk operations only target checked records in the current search/category.
  const selected = visible.filter((item) => selectedIds.has(item.id))
  const allSelected = visible.length > 0 && selected.length === visible.length
  const toggleSelected = (id: string) => {
    setBatchResult(null)
    setSelectedIds((current) => {
      const next = new Set(current)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }
  return (
    <div className={styles.sidebar}>
      <header className={styles.header}>
        {mobile && (
          <Dialog.Close asChild>
            <Button variant="ghost" size="icon" aria-label="关闭聊天记录">
              <X size={19} />
            </Button>
          </Dialog.Close>
        )}
        <span className={styles.spaceName}>
          <House size={15} />
          {session.householdName}
        </span>
        <span className={styles.localDot} />
      </header>
      <NavLink
        to="/chat"
        className={styles.newChat}
        onClick={() => {
          resetDraft()
          onSelect?.()
        }}
      >
        <SquarePen size={17} />
        <span>新对话</span>
        <span className={styles.newHint}>＋</span>
      </NavLink>
      <div className={styles.search}>
        <Search size={15} aria-hidden="true" />
        <Input
          value={search}
          onChange={(event) => {
            setSearch(event.target.value)
            clearSelection()
          }}
          disabled={batch.isPending}
          aria-label="搜索聊天记录"
          placeholder="搜索对话"
        />
      </div>
      <div className={styles.filters} aria-label="聊天分类">
        <div className={styles.tabs}>
          {(['active', 'archived', 'trash'] as const).map((value) => (
            <button
              key={value}
              aria-pressed={view === value}
              disabled={batch.isPending}
              onClick={() => {
                setView(value)
                setSelecting(false)
                clearSelection()
              }}
            >
              {{ active: '对话', archived: '已归档', trash: '回收站' }[value]}
            </button>
          ))}
        </div>
        <div className={styles.folders}>
          <button
            aria-pressed={folderId === null}
            disabled={batch.isPending}
            onClick={() => {
              setFolderId(null)
              clearSelection()
            }}
          >
            全部分类
          </button>
          {folders.data?.map((folder) => (
            <div key={folder.id} className={styles.folderRow}>
              <button
                aria-pressed={folderId === folder.id}
                disabled={batch.isPending}
                onClick={() => {
                  setFolderId(folder.id)
                  clearSelection()
                }}
              >
                {folder.name}
              </button>
              <button
                aria-label={`重命名文件夹：${folder.name}`}
                onClick={() => {
                  folderForm.reset({ name: folder.name })
                  setFolderDialog({ id: folder.id, deleting: false })
                }}
              >
                重命名
              </button>
              <button
                aria-label={`删除文件夹：${folder.name}`}
                onClick={() =>
                  setFolderDialog({ id: folder.id, deleting: true })
                }
              >
                删除
              </button>
            </div>
          ))}
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              folderForm.reset({ name: '' })
              setFolderDialog({ id: null, deleting: false })
            }}
          >
            ＋ 新建文件夹
          </Button>
        </div>
        {folders.isError && (
          <p role="alert">{requestErrorMessage(folders.error)}</p>
        )}
      </div>
      {session.mode === 'api' && session.authenticated && (
        <section className={styles.pending} aria-label="待处理提案">
          <p className={styles.pendingLabel}>
            <ClipboardList size={13} aria-hidden="true" />
            待处理提案
          </p>
          {pendingProposals.isError && (
            <p className={styles.pendingEmpty} role="alert">
              {requestErrorMessage(pendingProposals.error)}
            </p>
          )}
          {pendingProposals.isSuccess &&
            (pendingProposals.data.length === 0 ? (
              <p className={styles.pendingEmpty}>暂无待处理</p>
            ) : (
              <ul className={styles.pendingList}>
                {pendingProposals.data.map((item) => (
                  <li key={item.result_ref}>
                    <button
                      type="button"
                      className={styles.pendingItem}
                      onClick={() => setProposalRef(item.result_ref)}
                    >
                      <span className={styles.pendingTitle}>
                        {item.title ?? proposalKindLabel(item.kind)}
                      </span>
                      <small>
                        {proposalKindLabel(item.kind)} ·{' '}
                        {displayTime(item.updated_at)}
                      </small>
                    </button>
                  </li>
                ))}
              </ul>
            ))}
        </section>
      )}
      {session.mode === 'preview' && (
        <section className={styles.pending} aria-label="待处理提案">
          <p className={styles.pendingLabel}>
            <ClipboardList size={13} aria-hidden="true" />
            待处理提案
          </p>
          <p className={styles.pendingEmpty}>暂无待处理</p>
        </section>
      )}
      {view !== 'trash' && (
        <section className={styles.batch} aria-label="批量管理聊天记录">
          <div className={styles.batchHeading}>
            <span>
              {selecting ? `已选择 ${selected.length} 段` : '聊天记录'}
            </span>
            <Button
              size="sm"
              variant="ghost"
              disabled={batch.isPending}
              aria-pressed={selecting}
              onClick={() => {
                setSelecting(!selecting)
                clearSelection()
              }}
            >
              {selecting ? '退出多选' : '批量管理'}
            </Button>
          </div>
          {selecting && (
            <>
              <label className={styles.selectAll}>
                <input
                  type="checkbox"
                  aria-label="全选当前结果"
                  checked={allSelected}
                  ref={(node) => {
                    if (node)
                      node.indeterminate = selected.length > 0 && !allSelected
                  }}
                  disabled={batch.isPending || !visible.length}
                  onChange={() => {
                    setBatchResult(null)
                    setSelectedIds(
                      new Set(
                        allSelected ? [] : visible.map((item) => item.id),
                      ),
                    )
                  }}
                />
                全选当前结果（{visible.length}）
              </label>
              <div className={styles.batchButtons}>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={
                    batch.isPending || !selected.length || !folders.data?.length
                  }
                  onClick={() =>
                    setBatchDialog({ action: 'move', conversations: selected })
                  }
                >
                  加入文件夹
                </Button>
                <Button
                  size="sm"
                  variant="destructive"
                  disabled={batch.isPending || !selected.length}
                  onClick={() =>
                    setBatchDialog({
                      action: 'delete',
                      conversations: selected,
                    })
                  }
                >
                  批量删除
                </Button>
              </div>
              {folders.isSuccess && !folders.data.length && (
                <p className={styles.batchHint}>先新建文件夹，再批量加入。</p>
              )}
            </>
          )}
          {batchResult && (
            <div
              className={styles.batchResult}
              role={batchResult.failed.length ? 'alert' : 'status'}
            >
              <p>
                已完成 {batchResult.succeeded.length} 段
                {batchResult.failed.length
                  ? `，${batchResult.failed.length} 段未完成，已保留勾选`
                  : ''}
                。
              </p>
              {batchResult.failed.length > 0 && (
                <ul>
                  {batchResult.failed.map(({ conversation, error }) => (
                    <li key={conversation.id}>
                      {conversation.title}：{requestErrorMessage(error)}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </section>
      )}
      <div className={styles.groups}>
        {conversations.isPending && (
          <div
            className={styles.loading}
            role="status"
            aria-label="正在读取聊天记录"
          >
            <span />
            <span />
            <span />
          </div>
        )}
        {conversations.isError && (
          <div className={styles.empty}>
            <p>记录暂不可用</p>
            <span>暂时无法读取这个家庭的聊天记录，请稍后重试。</span>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                void conversations.refetch()
              }}
            >
              重新读取
            </Button>
          </div>
        )}
        {!conversations.isPending &&
          !conversations.isError &&
          visible.length === 0 && (
            <div className={styles.empty}>
              <p>{search ? '没有匹配的对话' : '从一段新对话开始'}</p>
              <span>
                {search ? '试试其他关键词。' : '你的聊天记录会保存在这里。'}
              </span>
            </div>
          )}
        <HistoryGroup
          conversations={visible}
          onSelect={onSelect}
          selection={
            selecting
              ? {
                  ids: selectedIds,
                  disabled: batch.isPending,
                  onToggle: toggleSelected,
                }
              : undefined
          }
        />
      </div>
      {batchDialog && (
        <HistoryBatchDialog
          action={batchDialog.action}
          conversations={batchDialog.conversations}
          folders={folders.data ?? []}
          pending={batch.isPending}
          completed={batch.completed}
          onClose={() => setBatchDialog(null)}
          onConfirm={async (folderId) => {
            const result = await batch.mutateAsync({ ...batchDialog, folderId })
            setBatchResult(result)
            setSelectedIds(
              new Set(result.failed.map(({ conversation }) => conversation.id)),
            )
            setBatchDialog(null)
          }}
        />
      )}
      {folderDialog && (
        <Modal
          title={
            folderDialog.deleting
              ? '删除文件夹？'
              : folderDialog.id
                ? '重命名文件夹'
                : '新建文件夹'
          }
          description={
            folderDialog.deleting
              ? '聊天记录会移回未分类，不会被删除。'
              : '用于分类聊天记录。'
          }
          onClose={() => {
            if (!saveFolder.isPending) setFolderDialog(null)
          }}
        >
          <form
            className={styles.folderForm}
            onSubmit={folderForm.handleSubmit(async ({ name }) => {
              try {
                await saveFolder.mutateAsync({ id: folderDialog.id, name })
                setFolderDialog(null)
              } catch {
                /* Display mutation error. */
              }
            })}
          >
            {!folderDialog.deleting && (
              <Input
                aria-label="文件夹名称"
                autoFocus
                {...folderForm.register('name')}
              />
            )}
            {folderForm.formState.errors.name && !folderDialog.deleting && (
              <p role="alert">{folderForm.formState.errors.name.message}</p>
            )}
            {saveFolder.isError && (
              <p role="alert">{requestErrorMessage(saveFolder.error)}</p>
            )}
            {folderDialog.deleting ? (
              <Button
                variant="destructive"
                disabled={saveFolder.isPending}
                onClick={() =>
                  saveFolder.mutate(
                    { id: folderDialog.id, name: null },
                    {
                      onSuccess: () => {
                        if (folderId === folderDialog.id) setFolderId(null)
                        setFolderDialog(null)
                      },
                    },
                  )
                }
              >
                删除文件夹
              </Button>
            ) : (
              <Button type="submit" disabled={saveFolder.isPending}>
                保存
              </Button>
            )}
          </form>
        </Modal>
      )}
      {proposalRef && (
        <ProposalDialog
          resultRef={proposalRef}
          onClose={() => setProposalRef(null)}
        />
      )}
      <footer className={styles.footer}>
        <span className={styles.footerDot} />
        {session.mode === 'preview' ? '界面预览' : '家庭共享空间'}
        <span>{session.mode === 'preview' ? '示例记录' : '当前会话'}</span>
      </footer>
    </div>
  )
}
