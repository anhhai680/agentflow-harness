import { Clock } from "./clock";

export class SystemClock implements Clock {
  now() {
    return new Date();
  }
}
