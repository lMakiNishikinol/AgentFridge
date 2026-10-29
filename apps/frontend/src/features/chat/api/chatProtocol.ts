import { z } from 'zod'

export const acceptedSchema = z.object({
  request_id: z.string(),
  thread_id: z.string(),
  task_id: z.string(),
  agent: z.enum(['main', 'health']),
  route_id: z.string().regex(/^[0-9a-f]{8}$/),
  state: z.literal('queued'),
})

export const chatRequestSchema = z.object({
  agent: z.enum(['main', 'health']),
  route_id: z.string().regex(/^[0-9a-f]{8}$/).nullable(),
  query: z.string().min(1).max(16000).refine(value => value.trim().length > 0),
  thread_id: z.string().regex(/^[A-Za-z0-9_.:-]{1,64}$/).nullable(),
  reply_to_request_id: z.string().regex(/^[A-Za-z0-9_.:-]{1,128}$/).nullable(),
}).strict().superRefine((value, ctx) => {
  if ((value.route_id === null) !== (value.thread_id === null)
      || (value.reply_to_request_id !== null && value.thread_id === null)) {
    ctx.addIssue({ code: 'custom', message: 'Conversation references are incomplete' })
  }
})
