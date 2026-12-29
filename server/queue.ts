import { send } from '@vercel/queue'

export type Wake = { id: string; tick: number }
export type Publish = (message: Wake, delay: number) => Promise<void>
// Only the job id and a monotone generation enter Vercel Queues. Consumers
// serialize on that row, so a redelivery can never start a second command.
export const publish: Publish = async (message, delay) => {
  await send('paper-jobs', message, { delaySeconds: delay, retentionSeconds: 604800 })
}
