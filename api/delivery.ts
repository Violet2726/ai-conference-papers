import { receive } from '../cloud/delivery.ts'
import { endpoint } from '../cloud/http.ts'

export default endpoint(receive)
