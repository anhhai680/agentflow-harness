package org.acme.billing;

public class BillerTest {
    public void billsInMoney() {
        Biller biller = new Biller();
        biller.bill(5);
    }
}
