import { receive } from '../server/delivery.ts'
import { endpoint } from '../server/http.ts'

export default endpoint(receive)
