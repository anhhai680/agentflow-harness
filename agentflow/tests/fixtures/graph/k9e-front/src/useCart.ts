import { create } from "zustand";
interface CartLine { sku: string; qty: number }
interface CartState { lines: CartLine[] }
export const useCart = create<CartState>()((set) => ({ lines: [] }));
