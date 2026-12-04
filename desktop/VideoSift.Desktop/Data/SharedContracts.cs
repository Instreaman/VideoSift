using System.Text.Json;
using Json.Schema;

namespace VideoSift.Desktop.Data;

internal static class SharedContracts
{
    private static readonly Lazy<(JsonSchema Knowledge, JsonSchema Rpc)> Schemas = new(Build);

    private static (JsonSchema, JsonSchema) Build()
    {
        var options = new BuildOptions { SchemaRegistry = new SchemaRegistry() };
        JsonSchema Load(string name)
        {
            using var stream = typeof(SharedContracts).Assembly.GetManifestResourceStream($"contracts.{name}.schema.json")
                ?? throw new InvalidOperationException("Missing bundled contract");
            using var reader = new StreamReader(stream);
            var schema = JsonSchema.FromText(reader.ReadToEnd(), options);
            options.SchemaRegistry.Register(schema);
            return schema;
        }
        Load("domain");
        return (Load("knowledge"), Load("rpc"));
    }

    public static void Validate(JsonElement value, bool rpc = false)
    {
        var schema = rpc ? Schemas.Value.Rpc : Schemas.Value.Knowledge;
        if (!schema.Evaluate(value).IsValid)
            throw new InvalidDataException("Invalid document");
    }

    // The shared schemas bound these integers. JSON also permits decimal and exponent notation.
    public static long ReadInteger(JsonElement value)
    {
        if (value.TryGetInt64(out long integer)) return integer;
        if (value.TryGetDecimal(out decimal number) && number >= long.MinValue && number <= long.MaxValue)
        {
            integer = (long)number;
            // Decimal parsing can round a long fraction. Require exact numeric equality.
            if (JsonElement.DeepEquals(value, JsonSerializer.SerializeToElement(integer))) return integer;
        }
        throw new InvalidDataException("Invalid integer");
    }
}
