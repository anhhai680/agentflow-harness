using Acme.Billing.Api;

namespace Acme.Billing.Tests
{
    public class BillerTests
    {
        public void BillsInAmounts()
        {
            var biller = new Biller();
            biller.Bill("c-1", 5m);
        }
    }
}
