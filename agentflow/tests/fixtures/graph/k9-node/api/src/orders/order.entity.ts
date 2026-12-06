import { Entity, PrimaryColumn } from "typeorm";

@Entity()
export class Order {
  @PrimaryColumn()
  id: string;

  constructor(id: string) {
    this.id = id;
  }
}
