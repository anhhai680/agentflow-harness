import { HttpClient } from "@angular/common/http";

export class BaseService {
  constructor(private http: HttpClient) {}

  baseUrl = "";

  get(url: string) {
    return this.http.get(this.baseUrl + url);
  }
}
