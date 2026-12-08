import express from "express";
import { OrdersService } from "./orders.service";
const router = express.Router();
const service = new OrdersService();
router.get("/orders", (req, res) => res.json(service.list()));
export default router;
