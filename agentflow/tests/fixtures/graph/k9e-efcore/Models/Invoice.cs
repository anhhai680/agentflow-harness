using System.ComponentModel.DataAnnotations.Schema;

namespace Shop.Models
{
    [Table("invoices")]
    public class Invoice
    {
        public int Id { get; set; }
        public decimal Total { get; set; }
    }
}
