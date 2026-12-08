import { defineStore } from "pinia";
interface UserState { name: string }
export const useUserStore = defineStore("user", { state: (): UserState => ({ name: "" }) });
