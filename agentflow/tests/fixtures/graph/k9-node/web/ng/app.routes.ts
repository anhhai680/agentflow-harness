import { Routes } from "@angular/router";

export class OrderListComponent {}

export const routes: Routes = [
  { path: "orders", component: OrderListComponent },
  { path: "reports", loadComponent: () => import("./reports.component").then((m) => m.ReportsComponent) },
];
