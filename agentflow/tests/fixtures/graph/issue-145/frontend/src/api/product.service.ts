import { ConfigUrlApi as Api } from "../config/url-api";
import { BaseService } from "./base.service";

export class ProductService extends BaseService {
  list() {
    return this.get(Api.Urls.ListByIds);
  }
}
