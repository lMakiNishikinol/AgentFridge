import Modal from '@/shared/components/Modal/Modal'
import ProposalCard from '@/features/proposals/components/ProposalCard/ProposalCard'

/** 侧栏点开待处理提案：直接复用同一张 ProposalCard，不复制卡片逻辑。 */
export default function ProposalDialog({
  resultRef,
  onClose,
}: {
  resultRef: string
  onClose: () => void
}) {
  return (
    <Modal
      title="待处理提案"
      description="确认前请核对提案内容与复核状态。"
      onClose={onClose}
    >
      <ProposalCard resultRef={resultRef} />
    </Modal>
  )
}
