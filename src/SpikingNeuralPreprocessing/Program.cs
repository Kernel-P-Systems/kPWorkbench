using System;

namespace SpikingNeuralPreprocessing;

class Program
{
    static void Main(string[] args)
    {
        if (args.Length < 2 || args.Length > 3)
        {
            Console.WriteLine("Usage: program.exe <sourceFilePath> <destinationFilePath> [kplOutputPath]");
            Console.WriteLine("  .xml source: destination is the kP-Lingua file.");
            Console.WriteLine("  .pli/.snapse/.txt source: destination is the intermediate XML, kP-Lingua goes to kplOutputPath (default: destination with .kpl).");
            return;
        }

        string sourceFilePath = args[0];
        string destinationFilePath = args[1];
        if (string.IsNullOrWhiteSpace(sourceFilePath) || string.IsNullOrWhiteSpace(destinationFilePath))
        {
            Console.WriteLine("Both source and destination file paths are required.");
            return;
        }

        SpikingNeuralParser spikingNeuralParser = new SpikingNeuralParser();
        spikingNeuralParser.Parse(sourceFilePath, destinationFilePath, args.Length == 3 ? args[2] : null);
 
        Console.WriteLine("Execution completed.");
    }
}